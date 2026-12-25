# Tattva AI OS - Agent 02

A small, dependency-free lead-generation web app with a Python HTTP server and SQLite storage.

## Requirements

- Python 3.9 or newer
- A Brave Search API key for live discovery
- Optional OpenAI API key for model-assisted qualification; without it, evidence-based scoring is used

## Run on Windows PowerShell

```powershell
$env:BRAVE_SEARCH_API_KEY = "your-brave-search-key"
$env:OPENAI_API_KEY = "your-openai-key" # optional
$env:OPENAI_MODEL = "gpt-4o-mini"        # optional
python app.py
```

Open <http://127.0.0.1:8000>. To choose another port, set `$env:PORT` before starting the server. Keep the server running for scheduled discovery. The default schedule is manual; hourly, daily, and weekly schedules run in the background while this process is active.

The SQLite database is created at `data/leads.db`. Back it up before moving or replacing the app folder. API keys are read only from process environment variables and are not stored in the database.

## Discovery and data handling

Discovery uses Brave Search API results and does not fetch or crawl candidate websites. Contact details and company facts are populated only when present in returned search-result text; unavailable values remain `Not Found`. Company-name and domain uniqueness constraints prevent duplicate records. Configure target countries, industries, company sizes, services, per-run lead limit, and frequency in Discovery setup.

Qualification uses the OpenAI API when configured and falls back to conservative, evidence-based scoring if it is unavailable. Scores are heuristic indicators, not verified buying intent. Review source URLs and verify information before outreach. CSV export includes all stored leads and is UTF-8/Excel friendly.

## Local-only deployment

The server binds to `127.0.0.1` by default and has no authentication. Do not expose it directly to a network or the public internet. Add an authenticated reverse proxy and appropriate access controls before any shared deployment.
