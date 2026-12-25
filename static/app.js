const state = {
  view: "overview",
  page: 1,
  perPage: 10,
  sort: "discovered_at",
  direction: "desc",
  leadId: null,
  searchConfigured: false,
  aiConfigured: false,
  toastTimer: null,
  searchTimer: null,
};

const services = [
  "Website Development", "Software Development", "AI Automation", "AI Chatbots",
  "CRM Development", "Mobile App Development", "Digital Transformation", "Workflow Automation",
];
const sizes = ["Startup", "Small business", "Medium-sized business", "Growing enterprise"];
const pipelineStatuses = ["New", "Contacted", "Qualified", "Proposal", "Won", "Lost"];
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function escapeHTML(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const type = response.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await response.json() : null;
  if (!response.ok) throw new Error(data?.error || `Request failed (${response.status}).`);
  return data;
}

function toast(message, error = false) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.toggle("error", error);
  element.classList.add("visible");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => element.classList.remove("visible"), 3600);
}

function formatDate(value, includeTime = false) {
  if (!value) return "Not Found";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Not Found";
  return new Intl.DateTimeFormat(undefined, includeTime
    ? { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" }
    : { month: "short", day: "numeric", year: "numeric" }).format(date);
}

function displayLocation(lead) {
  const parts = [lead.city, lead.country].filter((part) => part && part !== "Not Found");
  return parts.length ? parts.join(", ") : "Not Found";
}

function classificationClass(classification) {
  if (classification === "Hot Lead") return "badge-hot";
  if (classification === "Warm Lead") return "badge-warm";
  return "badge-cold";
}

function companyCell(lead) {
  const initials = (lead.company_name || "?").trim().slice(0, 1);
  return `<div class="company-cell"><span class="company-monogram">${escapeHTML(initials)}</span><div><div class="company-name">${escapeHTML(lead.company_name)}</div><div class="company-site">${escapeHTML(lead.website === "Not Found" ? "Website not found" : lead.website)}</div></div></div>`;
}

function classificationBadge(lead) {
  return `<span class="badge ${classificationClass(lead.classification)}">${escapeHTML(lead.classification)}</span>`;
}

function scoreCell(lead) {
  const score = Math.max(0, Math.min(100, Number(lead.score) || 0));
  return `<div class="score-cell"><span>${score}</span><span class="score-track"><span style="width:${score}%"></span></span></div>`;
}

function statusOptions(current) {
  return pipelineStatuses.map((status) => `<option ${status === current ? "selected" : ""}>${status}</option>`).join("");
}

function renderRecent(leads) {
  const body = $("#recent-body");
  const empty = $("#recent-empty");
  if (!leads.length) {
    body.innerHTML = "";
    empty.classList.add("visible");
    $(".recent-panel .table-wrap").classList.add("empty");
    return;
  }
  empty.classList.remove("visible");
  $(".recent-panel .table-wrap").classList.remove("empty");
  body.innerHTML = leads.map((lead) => `<tr data-lead-id="${lead.id}">
    <td>${companyCell(lead)}</td><td>${escapeHTML(lead.industry)}</td><td>${escapeHTML(displayLocation(lead))}</td>
    <td>${classificationBadge(lead)}</td><td>${escapeHTML(formatDate(lead.discovered_at))}</td>
    <td><button class="row-action" data-open-lead="${lead.id}" title="View lead details" aria-label="View ${escapeHTML(lead.company_name)}">›</button></td>
  </tr>`).join("");
}

function renderBars(target, items) {
  const element = $(target);
  if (!items.length) {
    element.innerHTML = '<div class="empty-state compact">No discovered leads yet.</div>';
    return;
  }
  const max = Math.max(...items.map((item) => item.count), 1);
  element.innerHTML = items.slice(0, 5).map((item) => `<div class="bar-row" title="${escapeHTML(item.name)}: ${item.count}">
    <span class="bar-label">${escapeHTML(item.name)}</span><span class="bar-track"><span class="bar-fill" style="width:${Math.max(4, item.count / max * 100)}%"></span></span>
    <span class="bar-count">${item.count}</span></div>`).join("");
}

async function loadOverview() {
  const data = await api("/api/dashboard");
  $("#metric-total").textContent = data.total;
  $("#metric-hot").textContent = data.hot;
  $("#metric-warm").textContent = data.warm;
  $("#metric-cold").textContent = data.cold;
  $("#nav-lead-count").textContent = data.total;
  renderBars("#industry-chart", data.industries || []);
  renderBars("#country-chart", data.countries || []);
  renderRecent(data.recent || []);
  const pulseTitle = $("#pulse-title");
  const pulseDescription = $("#pulse-description");
  if (!state.searchConfigured) {
    pulseTitle.textContent = "Search provider needed";
    pulseDescription.textContent = "Connect Brave Search to discover businesses.";
  } else {
    pulseTitle.textContent = "Ready for discovery";
    pulseDescription.textContent = state.aiConfigured ? "Search and AI qualification are connected." : "Search connected; evidence-based scoring is active.";
  }
}

function setSelectOptions(selector, items, placeholder) {
  const select = $(selector);
  const current = select.value;
  const unique = [...new Set(items.map((item) => item.name).filter((name) => name && name !== "Not Found"))];
  select.innerHTML = `<option value="">${placeholder}</option>` + unique.map((item) => `<option>${escapeHTML(item)}</option>`).join("");
  if (unique.includes(current)) select.value = current;
}

function leadQuery() {
  const params = new URLSearchParams({ page: state.page, perPage: state.perPage, sort: state.sort, direction: state.direction });
  const search = $("#lead-search").value.trim();
  const classification = $("#filter-classification").value;
  const industry = $("#filter-industry").value;
  const country = $("#filter-country").value;
  const status = $("#filter-status").value;
  if (search) params.set("search", search);
  if (classification) params.set("classification", classification);
  if (industry) params.set("industry", industry);
  if (country) params.set("country", country);
  if (status) params.set("status", status);
  return params;
}

async function loadLeads() {
  const [result, summary] = await Promise.all([api(`/api/leads?${leadQuery()}`), api("/api/dashboard")]);
  setSelectOptions("#filter-industry", summary.industries || [], "All industries");
  setSelectOptions("#filter-country", summary.countries || [], "All countries");
  const body = $("#leads-body");
  const empty = $("#leads-empty");
  if (!result.leads.length) {
    body.innerHTML = "";
    empty.classList.remove("hidden");
  } else {
    empty.classList.add("hidden");
    body.innerHTML = result.leads.map((lead) => `<tr data-lead-id="${lead.id}">
      <td>${companyCell(lead)}</td><td>${escapeHTML(lead.industry)}</td><td>${escapeHTML(displayLocation(lead))}</td>
      <td>${scoreCell(lead)}</td><td><select class="status-select" data-status-id="${lead.id}" aria-label="Status for ${escapeHTML(lead.company_name)}">${statusOptions(lead.status)}</select></td>
      <td>${escapeHTML(formatDate(lead.discovered_at))}</td><td><button class="row-action" data-open-lead="${lead.id}" title="View lead details" aria-label="View ${escapeHTML(lead.company_name)}">›</button></td>
    </tr>`).join("");
  }
  const start = result.total ? (result.page - 1) * result.perPage + 1 : 0;
  const end = Math.min(result.page * result.perPage, result.total);
  $("#result-count").textContent = result.total ? `${start}–${end} of ${result.total} leads` : "0 leads";
  const pages = Math.max(1, Math.ceil(result.total / result.perPage));
  $("#page-label").textContent = `${result.page} / ${pages}`;
  $("#page-prev").disabled = result.page <= 1;
  $("#page-next").disabled = result.page >= pages;
  $("#nav-lead-count").textContent = summary.total;
}

function renderChoices(container, name, options, selected) {
  $(container).innerHTML = options.map((option) => `<label class="choice-item"><input type="checkbox" name="${name}" value="${escapeHTML(option)}" ${selected.includes(option) ? "checked" : ""}><span>${escapeHTML(option)}</span></label>`).join("");
}

async function loadSettings() {
  const data = await api("/api/settings");
  const settings = data.settings;
  state.searchConfigured = data.searchConfigured;
  state.aiConfigured = data.aiConfigured;
  $("#target-countries").value = settings.targetCountries.join(", ");
  $("#target-industries").value = settings.targetIndustries.join(", ");
  $("#lead-limit").value = settings.maxLeads;
  $("#frequency").value = settings.frequency;
  renderChoices("#size-choices", "companySizes", sizes, settings.companySizes || []);
  renderChoices("#service-choices", "services", services, settings.services || []);
  const providerPill = $("#provider-pill");
  providerPill.classList.toggle("connected", state.searchConfigured);
  providerPill.classList.toggle("disconnected", !state.searchConfigured);
  $("#provider-label").textContent = state.searchConfigured ? "Search connected" : "Search not connected";
  $("#search-state").textContent = state.searchConfigured ? "Connected" : "Key required";
  $("#search-state").classList.toggle("connected", state.searchConfigured);
  $("#ai-state").textContent = state.aiConfigured ? "Connected" : "Optional";
  $("#ai-state").classList.toggle("connected", state.aiConfigured);
  $("#credential-notice").classList.toggle("hidden", state.searchConfigured);
  $("#system-status").textContent = state.searchConfigured ? "Search online" : "Search setup needed";
  if (data.lastDiscovery) $("#last-discovery").textContent = formatDate(data.lastDiscovery, true);
}

function selectedCheckboxes(name) {
  return $$(`input[name="${name}"]:checked`).map((input) => input.value);
}

async function saveSettings() {
  const parseList = (value) => value.split(",").map((item) => item.trim()).filter(Boolean);
  const settings = {
    targetCountries: parseList($("#target-countries").value),
    targetIndustries: parseList($("#target-industries").value),
    companySizes: selectedCheckboxes("companySizes"),
    services: selectedCheckboxes("services"),
    maxLeads: Number($("#lead-limit").value),
    frequency: $("#frequency").value,
  };
  await api("/api/settings", { method: "PUT", body: JSON.stringify({ settings }) });
  toast("Discovery settings saved.");
}

async function runDiscovery(button) {
  if (!state.searchConfigured) {
    toast("Add BRAVE_SEARCH_API_KEY to the server environment to enable discovery.", true);
    return;
  }
  if (button.id === "run-now") {
    try {
      await saveSettings();
    } catch (error) {
      toast(error.message, true);
      return;
    }
  }
  const original = button.innerHTML;
  button.disabled = true;
  button.innerHTML = '<span class="button-icon">◌</span> Searching...';
  try {
    const result = await api("/api/discover", { method: "POST", body: "{}" });
    toast(`${result.message} Added ${result.added}; duplicates skipped: ${result.duplicates}.`);
    await Promise.all([loadOverview(), loadLeads(), loadSettings()]);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = original;
  }
}

function safeExternalURL(value) {
  try {
    const url = new URL(value);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "#";
  } catch {
    return "#";
  }
}

async function openLead(id) {
  try {
    const { lead } = await api(`/api/leads/${id}`);
    state.leadId = lead.id;
    const form = $("#lead-form");
    form.elements.id.value = lead.id;
    for (const name of ["company_name", "industry", "country", "city", "status", "website", "email", "phone", "linkedin", "description", "reason"]) {
      form.elements[name].value = lead[name] || "Not Found";
    }
    form.elements.requirements.value = (lead.requirements || []).join(", ");
    $("#drawer-title").textContent = lead.company_name;
    $("#drawer-score-value").textContent = lead.score;
    $("#drawer-classification").className = `badge ${classificationClass(lead.classification)}`;
    $("#drawer-classification").textContent = lead.classification;
    $("#drawer-score-explanation").textContent = lead.score_explanation || "Not Found";
    $("#source-link").href = safeExternalURL(lead.source_url);
    $("#drawer-meta").textContent = `Discovered ${formatDate(lead.discovered_at, true)} · Updated ${formatDate(lead.updated_at, true)}`;
    $("#lead-drawer").classList.add("open");
    $("#lead-drawer").setAttribute("aria-hidden", "false");
    $("#drawer-backdrop").classList.remove("hidden");
    setTimeout(() => form.elements.company_name.focus(), 100);
  } catch (error) {
    toast(error.message, true);
  }
}

function closeDrawer() {
  $("#lead-drawer").classList.remove("open");
  $("#lead-drawer").setAttribute("aria-hidden", "true");
  $("#drawer-backdrop").classList.add("hidden");
  state.leadId = null;
}

async function saveLead(event) {
  event.preventDefault();
  const form = event.currentTarget;
  const data = Object.fromEntries(new FormData(form).entries());
  data.requirements = data.requirements.split(",").map((item) => item.trim()).filter(Boolean);
  delete data.id;
  try {
    await api(`/api/leads/${state.leadId}`, { method: "PUT", body: JSON.stringify(data) });
    toast("Lead updated.");
    closeDrawer();
    await Promise.all([loadOverview(), loadLeads()]);
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteLead() {
  if (!state.leadId || !window.confirm("Delete this lead permanently?")) return;
  try {
    await api(`/api/leads/${state.leadId}`, { method: "DELETE" });
    closeDrawer();
    state.page = 1;
    toast("Lead deleted.");
    await Promise.all([loadOverview(), loadLeads()]);
  } catch (error) {
    toast(error.message, true);
  }
}

function navigate(view) {
  if (!["overview", "leads", "automation"].includes(view)) return;
  state.view = view;
  $$(".view").forEach((section) => section.classList.toggle("active", section.id === `view-${view}`));
  $$(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.view === view));
  if (view === "leads") loadLeads().catch((error) => toast(error.message, true));
  if (view === "overview") loadOverview().catch((error) => toast(error.message, true));
}

function downloadCSV() {
  window.location.href = "/api/export.csv";
}

function bindEvents() {
  document.addEventListener("click", (event) => {
    const nav = event.target.closest("[data-view]");
    if (nav) navigate(nav.dataset.view);
    const open = event.target.closest("[data-open-lead]");
    if (open) openLead(open.dataset.openLead);
    const row = event.target.closest("tr[data-lead-id]");
    if (row && !event.target.closest("button, select, a")) openLead(row.dataset.leadId);
  });

  $("#discover-button").addEventListener("click", (event) => runDiscovery(event.currentTarget));
  $("#pipeline-discover").addEventListener("click", (event) => runDiscovery(event.currentTarget));
  $("#run-now").addEventListener("click", (event) => runDiscovery(event.currentTarget));
  $("#export-button").addEventListener("click", downloadCSV);
  $("#pipeline-export").addEventListener("click", downloadCSV);
  $("#settings-save").addEventListener("click", () => saveSettings().catch((error) => toast(error.message, true)));
  $("#lead-form").addEventListener("submit", saveLead);
  $("#lead-delete").addEventListener("click", deleteLead);
  $("#drawer-close").addEventListener("click", closeDrawer);
  $("#drawer-backdrop").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeDrawer();
    if (event.key === "/" && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) {
      event.preventDefault();
      navigate("leads");
      $("#lead-search").focus();
    }
  });

  $("#lead-search").addEventListener("input", () => {
    clearTimeout(state.searchTimer);
    state.page = 1;
    state.searchTimer = setTimeout(() => loadLeads().catch((error) => toast(error.message, true)), 180);
  });
  ["#filter-classification", "#filter-industry", "#filter-country", "#filter-status"].forEach((selector) => {
    $(selector).addEventListener("change", () => {
      state.page = 1;
      loadLeads().catch((error) => toast(error.message, true));
    });
  });
  $("#page-prev").addEventListener("click", () => { state.page = Math.max(1, state.page - 1); loadLeads().catch((error) => toast(error.message, true)); });
  $("#page-next").addEventListener("click", () => { state.page += 1; loadLeads().catch((error) => toast(error.message, true)); });
  $$(".sort-button").forEach((button) => button.addEventListener("click", () => {
    state.direction = state.sort === button.dataset.sort && state.direction === "asc" ? "desc" : "asc";
    state.sort = button.dataset.sort;
    loadLeads().catch((error) => toast(error.message, true));
  }));
  $("#leads-body").addEventListener("change", async (event) => {
    const select = event.target.closest("[data-status-id]");
    if (!select) return;
    try {
      await api(`/api/leads/${select.dataset.statusId}`, { method: "PUT", body: JSON.stringify({ status: select.value }) });
      toast("Pipeline status updated.");
    } catch (error) {
      toast(error.message, true);
      loadLeads();
    }
  });
}

async function init() {
  bindEvents();
  try {
    await loadSettings();
    await Promise.all([loadOverview(), loadLeads()]);
  } catch (error) {
    $("#system-status").textContent = "Server unavailable";
    toast(error.message, true);
  }
}

init();