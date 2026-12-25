import csv
import io
import html
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
from mimetypes import guess_type


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "leads.db"
HOST = "127.0.0.1"
PORT = int(os.environ.get("PORT", "8000"))
NOT_FOUND = "Not Found"
DEFAULT_SETTINGS = {
    "targetCountries": ["United States"],
    "targetIndustries": ["Technology"],
    "companySizes": ["Startup", "Small business", "Medium-sized business"],
    "services": ["Website Development", "AI Automation", "AI Chatbots", "Workflow Automation"],
    "maxLeads": 10,
    "frequency": "Manual only",
}
PIPELINE_STATUSES = {"New", "Contacted", "Qualified", "Proposal", "Won", "Lost"}
CLASSIFICATIONS = {"Hot Lead", "Warm Lead", "Cold Lead"}
DISCOVERY_LOCK = threading.Lock()
EDITABLE_FIELDS = {
    "company_name", "industry", "country", "city", "website", "email", "phone",
    "linkedin", "description", "requirements", "reason", "score", "classification",
    "score_explanation", "status",
}


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect_db():
    DATA_DIR.mkdir(exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    return connection


def initialize_db():
    with connect_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                company_key TEXT NOT NULL UNIQUE,
                domain TEXT UNIQUE,
                industry TEXT NOT NULL DEFAULT 'Not Found',
                country TEXT NOT NULL DEFAULT 'Not Found',
                city TEXT NOT NULL DEFAULT 'Not Found',
                website TEXT NOT NULL DEFAULT 'Not Found',
                email TEXT NOT NULL DEFAULT 'Not Found',
                phone TEXT NOT NULL DEFAULT 'Not Found',
                linkedin TEXT NOT NULL DEFAULT 'Not Found',
                description TEXT NOT NULL DEFAULT 'Not Found',
                requirements TEXT NOT NULL DEFAULT '[]',
                reason TEXT NOT NULL DEFAULT 'Not Found',
                source_url TEXT NOT NULL,
                discovered_at TEXT NOT NULL,
                score INTEGER NOT NULL DEFAULT 0,
                classification TEXT NOT NULL DEFAULT 'Cold Lead',
                score_explanation TEXT NOT NULL DEFAULT 'Not Found',
                status TEXT NOT NULL DEFAULT 'New',
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS leads_discovered_at_idx ON leads(discovered_at DESC);
            CREATE INDEX IF NOT EXISTS leads_country_idx ON leads(country);
            CREATE INDEX IF NOT EXISTS leads_industry_idx ON leads(industry);
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO app_settings(key, value) VALUES('discovery', ?)",
            (json.dumps(DEFAULT_SETTINGS),),
        )


def lead_dict(row):
    lead = dict(row)
    lead["requirements"] = json.loads(lead["requirements"] or "[]")
    return lead


class AgentHandler(BaseHTTPRequestHandler):
    server_version = "TattvaLeadAgent/1.0"

    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length > 1_000_000:
            raise ValueError("Request body is too large.")
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            return self.send_json({"ok": True, "searchConfigured": bool(os.environ.get("BRAVE_SEARCH_API_KEY"))})
        if parsed.path == "/api/settings":
            with connect_db() as db:
                last_run = db.execute("SELECT value FROM app_meta WHERE key='last_discovery'").fetchone()
            return self.send_json({"settings": get_settings(), "lastDiscovery": last_run["value"] if last_run else None, "searchConfigured": bool(os.environ.get("BRAVE_SEARCH_API_KEY")), "aiConfigured": bool(os.environ.get("OPENAI_API_KEY"))})
        if parsed.path == "/api/leads":
            try:
                return self.send_json(list_leads(parse_qs(parsed.query)))
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
        if parsed.path.startswith("/api/leads/"):
            return get_lead(parsed.path.rsplit("/", 1)[-1], self)
        if parsed.path == "/api/dashboard":
            return self.send_json(dashboard_summary())
        if parsed.path == "/api/export.csv":
            return export_csv(self)
        if parsed.path == "/":
            return serve_static(self, "index.html")
        if parsed.path.startswith("/static/"):
            return serve_static(self, parsed.path.removeprefix("/static/"))
        return self.send_json({"error": "Not found."}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/discover":
                return self.send_json(discover(self.read_json()), 200)
            if parsed.path == "/api/schedule/run":
                return self.send_json(discover({"scheduled": True}), 200)
            return self.send_json({"error": "Not found."}, 404)
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        except Exception as error:
            print("Request failed:", repr(error))
            return self.send_json({"error": "The request could not be completed."}, 500)

    def do_PUT(self):
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/settings":
                settings = save_settings(self.read_json())
                return self.send_json({"settings": settings})
            if parsed.path.startswith("/api/leads/"):
                return update_lead(parsed.path.rsplit("/", 1)[-1], self.read_json(), self)
            return self.send_json({"error": "Not found."}, 404)
        except ValueError as error:
            return self.send_json({"error": str(error)}, 400)
        except Exception as error:
            print("Request failed:", repr(error))
            return self.send_json({"error": "The request could not be completed."}, 500)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/leads/"):
            return delete_lead(parsed.path.rsplit("/", 1)[-1], self)
        return self.send_json({"error": "Not found."}, 404)


def get_settings():
    with connect_db() as db:
        row = db.execute("SELECT value FROM app_settings WHERE key='discovery'").fetchone()
    return json.loads(row["value"]) if row else dict(DEFAULT_SETTINGS)


def save_settings(payload):
    if not isinstance(payload, dict):
        raise ValueError("Settings must be an object.")
    settings = payload.get("settings", payload)
    if not isinstance(settings, dict):
        raise ValueError("Settings must be an object.")
    merged = dict(DEFAULT_SETTINGS)
    merged.update(settings)
    for key in ("targetCountries", "targetIndustries", "companySizes", "services"):
        value = merged.get(key)
        if not isinstance(value, list):
            raise ValueError(key + " must be a list.")
        merged[key] = [str(item).strip() for item in value if str(item).strip()][:30]
    if not merged["targetCountries"] or not merged["targetIndustries"]:
        raise ValueError("Add at least one target country and industry.")
    try:
        merged["maxLeads"] = max(1, min(100, int(merged.get("maxLeads", 10))))
    except (TypeError, ValueError):
        raise ValueError("Lead limit must be a number from 1 to 100.")
    if merged.get("frequency") not in {"Manual only", "Hourly", "Daily", "Weekly"}:
        raise ValueError("Choose a supported discovery frequency.")
    with connect_db() as db:
        db.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES('discovery', ?)", (json.dumps(merged),))
    return merged


def list_leads(query):
    def value(key, default=""):
        return query.get(key, [default])[0].strip()

    try:
        page = max(1, int(value("page", "1")))
        per_page = max(1, min(100, int(value("perPage", "20"))))
    except ValueError:
        raise ValueError("Page and page size must be numbers.")
    sort_fields = {
        "company_name": "company_name COLLATE NOCASE",
        "score": "score",
        "industry": "industry COLLATE NOCASE",
        "country": "country COLLATE NOCASE",
        "discovered_at": "discovered_at",
        "status": "status COLLATE NOCASE",
    }
    sort = sort_fields.get(value("sort", "discovered_at"), "discovered_at")
    direction = "ASC" if value("direction", "desc").lower() == "asc" else "DESC"
    clauses = []
    params = []
    search = value("search")
    if search:
        clauses.append("(company_name LIKE ? OR industry LIKE ? OR country LIKE ? OR description LIKE ?)")
        params.extend(["%" + search + "%"] * 4)
    for key, column in (("country", "country"), ("industry", "industry"), ("classification", "classification"), ("status", "status")):
        selected = value(key)
        if selected:
            clauses.append(column + " = ?")
            params.append(selected)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with connect_db() as db:
        total = db.execute("SELECT COUNT(*) FROM leads" + where, params).fetchone()[0]
        rows = db.execute(
            "SELECT * FROM leads" + where + " ORDER BY " + sort + " " + direction + ", id DESC LIMIT ? OFFSET ?",
            params + [per_page, (page - 1) * per_page],
        ).fetchall()
    return {"leads": [lead_dict(row) for row in rows], "total": total, "page": page, "perPage": per_page}


def dashboard_summary():
    with connect_db() as db:
        total = db.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
        classes = {row["classification"]: row["count"] for row in db.execute(
            "SELECT classification, COUNT(*) AS count FROM leads GROUP BY classification"
        )}
        industries = [dict(row) for row in db.execute(
            "SELECT industry AS name, COUNT(*) AS count FROM leads GROUP BY industry ORDER BY count DESC, name"
        )]
        countries = [dict(row) for row in db.execute(
            "SELECT country AS name, COUNT(*) AS count FROM leads GROUP BY country ORDER BY count DESC, name"
        )]
        recent = [lead_dict(row) for row in db.execute(
            "SELECT * FROM leads ORDER BY discovered_at DESC LIMIT 6"
        )]
    return {
        "total": total,
        "hot": classes.get("Hot Lead", 0),
        "warm": classes.get("Warm Lead", 0),
        "cold": classes.get("Cold Lead", 0),
        "industries": industries,
        "countries": countries,
        "recent": recent,
    }


def get_lead(lead_id, handler):
    try:
        numeric_id = int(lead_id)
    except ValueError:
        return handler.send_json({"error": "Lead not found."}, 404)
    with connect_db() as db:
        row = db.execute("SELECT * FROM leads WHERE id = ?", (numeric_id,)).fetchone()
    if not row:
        return handler.send_json({"error": "Lead not found."}, 404)
    handler.send_json({"lead": lead_dict(row)})


def update_lead(lead_id, payload, handler):
    try:
        numeric_id = int(lead_id)
    except ValueError:
        return handler.send_json({"error": "Lead not found."}, 404)
    changes = {key: value for key, value in payload.items() if key in EDITABLE_FIELDS}
    if not changes:
        return handler.send_json({"error": "No editable fields supplied."}, 400)
    if "company_name" in changes:
        changes["company_name"] = str(changes["company_name"]).strip()
        if not changes["company_name"]:
            return handler.send_json({"error": "Company name is required."}, 400)
        changes["company_key"] = company_key(changes["company_name"])
    if "requirements" in changes:
        if not isinstance(changes["requirements"], list):
            return handler.send_json({"error": "Requirements must be a list."}, 400)
        changes["requirements"] = json.dumps(changes["requirements"])
    if "score" in changes:
        try:
            changes["score"] = max(0, min(100, int(changes["score"])))
        except (TypeError, ValueError):
            return handler.send_json({"error": "Score must be between 0 and 100."}, 400)
    if "status" in changes and changes["status"] not in PIPELINE_STATUSES:
        return handler.send_json({"error": "Choose a supported lead status."}, 400)
    if "classification" in changes and changes["classification"] not in CLASSIFICATIONS:
        return handler.send_json({"error": "Choose a supported lead classification."}, 400)
    for field in EDITABLE_FIELDS - {"requirements", "score"}:
        if field in changes:
            changes[field] = str(changes[field]).strip() or NOT_FOUND
    changes["updated_at"] = now_utc()
    if "website" in changes:
        changes["domain"] = get_domain(changes["website"])
    fields = list(changes)
    assignments = ", ".join(field + " = ?" for field in fields)
    try:
        with connect_db() as db:
            cursor = db.execute(
                "UPDATE leads SET " + assignments + " WHERE id = ?",
                [changes[field] for field in fields] + [numeric_id],
            )
            if cursor.rowcount == 0:
                return handler.send_json({"error": "Lead not found."}, 404)
            row = db.execute("SELECT * FROM leads WHERE id = ?", (numeric_id,)).fetchone()
    except sqlite3.IntegrityError:
        return handler.send_json({"error": "Another lead already uses that company name or domain."}, 409)
    handler.send_json({"lead": lead_dict(row)})


def delete_lead(lead_id, handler):
    try:
        numeric_id = int(lead_id)
    except ValueError:
        return handler.send_json({"error": "Lead not found."}, 404)
    with connect_db() as db:
        cursor = db.execute("DELETE FROM leads WHERE id = ?", (numeric_id,))
    if cursor.rowcount == 0:
        return handler.send_json({"error": "Lead not found."}, 404)
    handler.send_json({"deleted": True})


def export_csv(handler):
    columns = [
        ("Company Name", "company_name"), ("Industry", "industry"), ("Country", "country"),
        ("City", "city"), ("Official Website", "website"), ("Business Email", "email"),
        ("Contact Number", "phone"), ("LinkedIn", "linkedin"), ("Company Description", "description"),
        ("Potential Technology Requirements", "requirements"), ("Reason", "reason"),
        ("Source URL", "source_url"), ("Date Discovered", "discovered_at"),
        ("Score", "score"), ("Classification", "classification"), ("Score Explanation", "score_explanation"),
        ("Status", "status"),
    ]
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([label for label, _ in columns])
    with connect_db() as db:
        rows = db.execute("SELECT * FROM leads ORDER BY discovered_at DESC").fetchall()
    for row in rows:
        lead = lead_dict(row)
        values = ["; ".join(lead[key]) if key == "requirements" else lead[key] for _, key in columns]
        writer.writerow([("'" + value if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")) else value) for value in values])
    body = ("\ufeff" + output.getvalue()).encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/csv; charset=utf-8")
    handler.send_header("Content-Disposition", "attachment; filename=tattva-leads.csv")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def discover(payload):
    api_key = os.environ.get("BRAVE_SEARCH_API_KEY")
    if not api_key:
        raise ValueError("Add BRAVE_SEARCH_API_KEY to the environment to enable discovery.")
    if not DISCOVERY_LOCK.acquire(blocking=False):
        raise ValueError("A discovery run is already in progress.")
    try:
        settings = get_settings()
        max_leads = min(100, max(1, int(payload.get("maxLeads", settings["maxLeads"]))))
        countries = settings["targetCountries"] or ["United States"]
        industries = settings["targetIndustries"] or ["Technology"]
        services = settings["services"]
        company_sizes = settings["companySizes"]
        candidates = []
        queries = []
        for country in countries:
            for industry in industries:
                if len(queries) >= 20:
                    break
                terms = " ".join(services[:3])
                sizes = " ".join(company_sizes[:2])
                queries.append((country, industry, "%s %s %s companies businesses %s" % (country, industry, sizes, terms)))
        for country, industry, query in queries:
            candidates.extend(search_brave(api_key, query, country, industry, services, max_leads))
            if len(candidates) >= max_leads * 2:
                break
        added = 0
        duplicates = 0
        attempted = 0
        seen_names = set()
        seen_domains = set()
        for candidate in candidates:
            key = company_key(candidate.get("company_name", ""))
            domain = candidate.get("domain")
            if not key or key in seen_names or domain and domain in seen_domains:
                duplicates += 1
                continue
            seen_names.add(key)
            if domain:
                seen_domains.add(domain)
            if lead_exists(key, domain):
                duplicates += 1
                continue
            if attempted >= max_leads:
                break
            attempted += 1
            qualification = qualify_lead(candidate)
            candidate.update(qualification)
            if store_lead(candidate):
                added += 1
            else:
                duplicates += 1
            if added >= max_leads:
                break
        with connect_db() as db:
            db.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES('last_discovery', ?)", (now_utc(),))
        return {
            "added": added,
            "duplicates": duplicates,
            "searched": len(queries),
            "message": "Discovery complete. Search-result evidence only; unverified fields remain Not Found.",
        }
    finally:
        DISCOVERY_LOCK.release()


def company_key(name):
    normalized = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode("ascii")
    normalized = re.sub(r"\b(incorporated|inc|llc|ltd|limited|corp|corporation|company|co)\b", " ", normalized.lower())
    return re.sub(r"[^a-z0-9]", "", normalized)


def get_domain(website):
    website = str(website or "").strip()
    if not website or website == NOT_FOUND:
        return None
    parsed = urlparse(website if "://" in website else "https://" + website)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if "." not in host or any(char.isspace() for char in host):
        return None
    return host


def clean_text(value):
    value = html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")))
    return re.sub(r"\s+", " ", value).strip()


def extract_company_name(title):
    title = clean_text(title)
    parts = re.split(r"\s+(?:\||—|–|-|:|»|›)\s+", title, maxsplit=1)
    name = parts[0].strip(" .,:|-")
    name = re.sub(r"^(?:home|welcome to)\s+", "", name, flags=re.IGNORECASE)
    if len(name) > 90 or len(name) < 2 or name.lower() in {"linkedin", "facebook", "instagram", "youtube"}:
        return ""
    return name


def looks_like_company_site(name, url):
    domain = get_domain(url)
    if not domain:
        return False
    blocked = ("linkedin.com", "facebook.com", "instagram.com", "youtube.com", "wikipedia.org", "crunchbase.com", "ycombinator.com", "techcrunch.com")
    if any(domain == item or domain.endswith("." + item) for item in blocked):
        return False
    company_tokens = set(re.findall(r"[a-z0-9]+", company_key(name)))
    host_tokens = set(re.findall(r"[a-z0-9]+", domain.split(".")[0]))
    return bool(company_tokens and host_tokens and ("".join(company_tokens) in "".join(host_tokens) or "".join(host_tokens) in "".join(company_tokens) or company_tokens & host_tokens))


def search_brave(api_key, query, target_country, target_industry, services, max_results):
    endpoint = "https://api.search.brave.com/res/v1/web/search?" + urlencode({"q": query, "count": min(20, max_results)})
    request = Request(endpoint, headers={"Accept": "application/json", "X-Subscription-Token": api_key, "User-Agent": "TattvaAILeadAgent/1.0"})
    try:
        with urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as error:
        if error.code == 429:
            raise ValueError("Brave Search rate limit reached. Wait before trying again.")
        raise ValueError("Brave Search returned HTTP %s." % error.code)
    except (URLError, TimeoutError, json.JSONDecodeError) as error:
        raise ValueError("Could not reach Brave Search: %s" % error)
    results = data.get("web", {}).get("results", [])
    candidates = []
    for item in results:
        title = extract_company_name(item.get("title", ""))
        url = clean_text(item.get("url", ""))
        description = clean_text(item.get("description", ""))[:1600]
        domain = get_domain(url)
        if not title or not domain or not url.startswith(("http://", "https://")):
            continue
        evidence = " ".join((title, description))
        website = url if looks_like_company_site(title, url) else NOT_FOUND
        linkedin = url if domain == "linkedin.com" or domain.endswith(".linkedin.com") and "/company/" in url else NOT_FOUND
        if linkedin != NOT_FOUND:
            website = NOT_FOUND
        email_match = re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", evidence, re.IGNORECASE)
        phone_match = re.search(r"(?<!\w)(?:\+?\d[\d ().-]{7,}\d)(?!\w)", evidence)
        country = target_country if target_country.casefold() in evidence.casefold() else NOT_FOUND
        industry = target_industry if target_industry.casefold() in evidence.casefold() else NOT_FOUND
        city_match = re.search(r"\b(?:based|located|headquartered) in ([A-Z][A-Za-z .'-]{1,45}?)(?:,\s*[A-Z][A-Za-z .'-]+|\.|;|$)", description)
        city = city_match.group(1).strip() if city_match and city_match.group(1).strip().casefold() != country.casefold() else NOT_FOUND
        linkedin_match = re.search(r"https?://(?:www\.)?linkedin\.com/company/[\w%./-]+", evidence, re.IGNORECASE)
        if linkedin == NOT_FOUND and linkedin_match:
            linkedin = linkedin_match.group(0).rstrip(".,)")
        candidates.append({
            "company_name": title,
            "industry": industry,
            "country": country,
            "city": city,
            "website": website,
            "domain": get_domain(website),
            "email": email_match.group(0) if email_match else NOT_FOUND,
            "phone": phone_match.group(0).strip() if phone_match else NOT_FOUND,
            "linkedin": linkedin,
            "description": description or NOT_FOUND,
            "requirements": detect_requirements(evidence, services),
            "reason": NOT_FOUND,
            "source_url": url,
            "discovered_at": now_utc(),
            "status": "New",
        })
    return candidates


def detect_requirements(evidence, services):
    keyword_groups = {
        "Website Development": r"website|web site|web development|online presence|e-commerce|ecommerce",
        "Software Development": r"software|custom platform|application development|product development",
        "AI Automation": r"artificial intelligence|\bai\b|machine learning|automation|automate",
        "AI Chatbots": r"chatbot|conversational ai|virtual assistant",
        "CRM Development": r"crm|customer relationship management|sales pipeline",
        "Mobile App Development": r"mobile app|mobile application|ios app|android app",
        "Digital Transformation": r"digital transformation|legacy system|moderniz(?:e|ation|ing)",
        "Workflow Automation": r"workflow automation|manual process|repetitive task|automate workflow",
    }
    configured = set(services)
    lower = evidence.casefold()
    return [service for service, pattern in keyword_groups.items() if service in configured and re.search(pattern, lower)]


def heuristic_qualification(lead):
    evidence = " ".join((lead.get("description", ""), lead.get("industry", ""), lead.get("company_name", ""))).casefold()
    requirements = lead.get("requirements", [])
    need = 28 if requirements else 0
    growth = 20 if re.search(r"startup|launched|funded|funding|growing|growth|expansion|hiring|series [a-f]", evidence) else 0
    digital = 25 if re.search(r"no website|outdated website|legacy website|poor online presence|digital presence", evidence) else 0
    automation = 15 if re.search(r"automation|automate|manual process|repetitive|artificial intelligence|\bai\b", evidence) else 0
    fit = 12 if re.search(r"technology|software|saas|e-commerce|digital|online", evidence) else 0
    score = min(100, need + growth + digital + automation + fit)
    classification = "Hot Lead" if score >= 70 else "Warm Lead" if score >= 40 else "Cold Lead"
    signals = []
    if requirements:
        signals.append("technology keywords: " + ", ".join(requirements[:3]))
    if growth:
        signals.append("growth-stage language")
    if digital:
        signals.append("a stated digital-presence gap")
    if automation:
        signals.append("automation or AI language")
    explanation = "Score reflects " + ("; ".join(signals) if signals else "limited explicit evidence in the search result") + "."
    reason = "Potential fit based on " + (", ".join(requirements[:3]) if requirements else "public business profile signals") + " in the search result; verify before outreach."
    return {"score": score, "classification": classification, "score_explanation": explanation, "reason": reason}


def qualify_lead(lead):
    qualified = heuristic_qualification(lead)
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        return qualified
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "Qualify business leads only from the provided public search-result evidence. Do not invent contacts, company facts, or requirements. Distinguish observed facts from potential needs. Return JSON with score (integer 0-100), classification (Hot Lead/Warm Lead/Cold Lead), score_explanation (one short sentence), reason (one short evidence-grounded sentence), and requirements (array of provided service names). Classification thresholds: Hot 70+, Warm 40-69, Cold 0-39. Be conservative."},
            {"role": "user", "content": json.dumps({"evidence": lead.get("description"), "company": lead.get("company_name"), "industry": lead.get("industry"), "country": lead.get("country"), "services": lead.get("requirements", [])}, ensure_ascii=False)},
        ],
        "temperature": 0.1,
    }
    request = Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=25) as response:
            response_data = json.loads(response.read().decode("utf-8"))
        result = json.loads(response_data["choices"][0]["message"]["content"])
        score = max(0, min(100, int(result.get("score", qualified["score"]))))
        classification = "Hot Lead" if score >= 70 else "Warm Lead" if score >= 40 else "Cold Lead"
        requirements = result.get("requirements", lead.get("requirements", []))
        allowed = set(get_settings().get("services", []))
        if not isinstance(requirements, list):
            requirements = lead.get("requirements", [])
        return {
            "score": score,
            "classification": classification,
            "score_explanation": clean_text(result.get("score_explanation", qualified["score_explanation"]))[:500],
            "reason": clean_text(result.get("reason", qualified["reason"]))[:500],
            "requirements": [item for item in requirements if item in allowed],
        }
    except Exception as error:
        print("AI qualification unavailable; using evidence-based score:", str(error))
        return qualified


def store_lead(lead):
    company = str(lead.get("company_name", "")).strip()
    key = company_key(company)
    if not key or not lead.get("source_url"):
        return False
    values = (
        company, key, lead.get("domain"), lead.get("industry", NOT_FOUND), lead.get("country", NOT_FOUND),
        lead.get("city", NOT_FOUND), lead.get("website", NOT_FOUND), lead.get("email", NOT_FOUND),
        lead.get("phone", NOT_FOUND), lead.get("linkedin", NOT_FOUND), lead.get("description", NOT_FOUND),
        json.dumps(lead.get("requirements", []), ensure_ascii=False), lead.get("reason", NOT_FOUND),
        lead["source_url"], lead.get("discovered_at", now_utc()), int(lead.get("score", 0)),
        lead.get("classification", "Cold Lead"), lead.get("score_explanation", NOT_FOUND),
        lead.get("status", "New"), now_utc(),
    )
    try:
        with connect_db() as db:
            cursor = db.execute(
                """INSERT INTO leads(company_name, company_key, domain, industry, country, city, website,
                email, phone, linkedin, description, requirements, reason, source_url, discovered_at,
                score, classification, score_explanation, status, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                values,
            )
        return cursor.rowcount == 1
    except sqlite3.IntegrityError:
        return False


def lead_exists(key, domain):
    with connect_db() as db:
        if domain:
            return db.execute("SELECT 1 FROM leads WHERE company_key = ? OR domain = ? LIMIT 1", (key, domain)).fetchone() is not None
        return db.execute("SELECT 1 FROM leads WHERE company_key = ? LIMIT 1", (key,)).fetchone() is not None


def serve_static(handler, relative_path):
    requested = (ROOT / relative_path).resolve()
    if requested != ROOT and ROOT not in requested.parents:
        return handler.send_error(404)
    if not requested.is_file():
        return handler.send_error(404)
    body = requested.read_bytes()
    content_type = guess_type(requested.name)[0] or "application/octet-stream"
    if content_type.startswith("text/") or content_type in {"application/javascript", "application/json"}:
        content_type += "; charset=utf-8"
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def scheduler_loop():
    while True:
        time.sleep(30)
        try:
            settings = get_settings()
            interval = {"Hourly": 3600, "Daily": 86400, "Weekly": 604800}.get(settings["frequency"])
            if not interval:
                continue
            with connect_db() as db:
                rows = {row["key"]: row["value"] for row in db.execute(
                    "SELECT key, value FROM app_meta WHERE key IN ('last_discovery', 'last_schedule_attempt')"
                )}
            now = datetime.now(timezone.utc)
            last = rows.get("last_discovery", "")
            attempted = rows.get("last_schedule_attempt", "")
            due = not last or (now - datetime.fromisoformat(last)).total_seconds() >= interval
            retry_allowed = not attempted or (now - datetime.fromisoformat(attempted)).total_seconds() >= 600
            if due and retry_allowed:
                with connect_db() as db:
                    db.execute("INSERT OR REPLACE INTO app_meta(key, value) VALUES('last_schedule_attempt', ?)", (now.isoformat(timespec="seconds"),))
                discover({"scheduled": True})
        except Exception as error:
            print("Scheduled discovery failed:", str(error))


def main():
    initialize_db()
    threading.Thread(target=scheduler_loop, daemon=True).start()
    print("Tattva AI Lead Generation Agent running at http://%s:%s" % (HOST, PORT))
    ThreadingHTTPServer((HOST, PORT), AgentHandler).serve_forever()


if __name__ == "__main__":
    main()