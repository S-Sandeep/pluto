# Pluto

Pluto is a React frontend with a FastAPI backend. The backend uses local JSON
storage by default, so MongoDB is not required for local development.

## Requirements

- Node.js 20 LTS and npm
- Python 3.11

## Run locally on Windows

Open two PowerShell terminals in the project folder.

### 1. Set up and start the backend

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m uvicorn server_json:app --reload --host 127.0.0.1 --port 8000
```

The API is available at <http://127.0.0.1:8000>; its interactive docs are at
<http://127.0.0.1:8000/docs>. If PowerShell blocks virtual-environment
activation, run `Set-ExecutionPolicy -Scope Process Bypass` in that terminal,
then activate again.

### 2. Set up and start the frontend

In the second terminal, from the project folder:

```powershell
cd frontend
npm ci
npm start
```

Open <http://localhost:3000>. The frontend calls the local API at port 8000.

## Optional configuration

The JSON backend needs no environment file or database credentials. You can
create `backend\.env` for optional settings such as `CORS_ORIGINS`,
`MOD_KEY`, and `EMERGENT_LLM_KEY`. Cached translations and English text work
without an AI service. Translating uncached non-English text requires the
Emergent integration package and API key; without them the API responds with
HTTP 503. AI-powered image moderation is not performed in JSON mode.

## Local backend limitations

The JSON backend runs a disclosed account that posts source-linked facts and
recent BBC Sport and NPR Music headlines. Music chart tracks are picked from
the current Billboard Hot 100 when available; the bot skips them rather than
reposting stale fallback data if the chart cannot be fetched. Bot posts display
anonymously but remain marked as automated accounts in the feed, and their
random reaction increases are labeled as simulated. Only bot-post counts are
changed; human-authored counts are untouched. Posts expire after 24 hours. The
bot checks the live sports and music feeds when it starts. The default posting
interval is 30 minutes (`BOT_INTERVAL_SECONDS`), and the
default reaction interval is 5 minutes (`PLUTO_ENGAGEMENT_INTERVAL`). Set
`BOTS_ENABLED=false` in `backend\.env` to disable automation.

To create a production frontend build, run `npm run build` from `frontend`.
