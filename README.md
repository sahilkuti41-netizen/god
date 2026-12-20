# InstaGroup Panel (Flask + Instagrapi Mobile API)

A lightweight, browser-free Instagram Group Management Panel built with **Python Flask**, **Flask-SocketIO**, and **Instagrapi Mobile API**. Designed for clean dark-mode operation and direct deployment to **Render** with **Gunicorn**.

> **Compliance & Safety Notice:** This panel uses standard Instagrapi mobile API methods (`login_by_sessionid`, `account_info`, `direct_threads`, `direct_send`) without Chromium, Playwright, Selenium, or any ban-evasion / anti-detection / restriction-bypass logic. Tasks stop immediately when Instagram returns rate limits, action restrictions, session expiration, or security verification challenges.

---

## Features

- **Multi-Account Session ID Login:** Validates sessions against Instagram before adding, encrypts session data at rest using Fernet (`cryptography`), never returns or logs session IDs, and reports clear errors for expired or challenged sessions.
- **Single Group Management:** Fetch Instagram Direct group conversations (with optional 1-to-1 toggle), view group names and thread IDs, load message templates, configure message interval and cap, and start/stop manually.
- **Multi Group Management:** Select multiple groups with independent message text, delay, max-message cap, live status, and per-group Start/Stop controls. Duplicate background workers for the same `(account, group)` are strictly prevented.
- **Message Configuration:** Create, edit, and delete reusable message templates with default delays.
- **Live WebSocket Dashboard:** Real-time updates for logs, message delivery confirmations (only logged after Instagram returns a confirmed message ID), running/failed tasks, active account, and start/stop events via Flask-SocketIO (`threading` mode + `simple-websocket`).
- **7 Clean, Responsive Pages:** Dashboard, Accounts, Single Group, Multi Group, Message Config, Live Logs, and Settings.
- **Optional Panel Password Gate:** Set `PANEL_PASSWORD` in production to protect the panel behind a login screen.
- **Graceful Shutdown:** Stops background worker threads cleanly on `SIGINT`, `SIGTERM`, and interpreter exit.

---

## Project Structure

```text
instagrapiby/
├── app.py                   # Flask + Socket.IO entrypoint & factory
├── config.py                # Environment-driven configuration
├── requirements.txt         # Minimal, browser-free dependencies
├── Procfile                 # Gunicorn production start command
├── render.yaml              # Render Blueprint (optional one-click deploy)
├── .env.example             # Sample environment variables
├── .gitignore
├── core/
│   ├── __init__.py
│   ├── storage.py           # SQLite storage with Fernet encryption
│   ├── logger.py            # Ring buffer + SQLite + WebSocket live logger
│   ├── instagram_client.py  # Instagrapi Mobile API wrapper & error classifier
│   ├── task_manager.py      # Duplicate-safe background task manager
│   └── validators.py        # Input validation & secret redaction
├── routes/
│   ├── __init__.py
│   ├── pages.py             # HTML routes for all 7 views
│   └── api.py               # REST JSON API endpoints
├── templates/               # Jinja2 dark modern templates
└── static/
    ├── css/styles.css       # Lightweight responsive dark stylesheet
    └── js/                  # Modular page scripts + shared Socket.IO client
```

---

## Local Setup

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure environment (optional for local use)
cp .env.example .env

# 4. Run the development server
python app.py
```

Open `http://127.0.0.1:5000` in your browser.

---

## Render Deployment Instructions

1. Push this folder directly to a **GitHub** repository.
2. Log in to **Render** (`https://dashboard.render.com`) and click **New → Web Service** (or **New → Blueprint** to use `render.yaml` automatically).
3. Connect your GitHub repository and configure:
   - **Runtime:** `Python 3`
   - **Build Command:** `pip install -r requirements.txt`
   - **Start Command:**
     ```bash
     gunicorn --worker-class gthread --workers 1 --threads 8 --timeout 120 --bind 0.0.0.0:$PORT "app:app"
     ```
   - **Health Check Path:** `/api/health`
4. **Important:** Keep `--workers 1` with `--worker-class gthread --threads 8` so all HTTP requests, WebSocket connections, and background task workers share one synchronized `TaskManager` instance and never create duplicate workers.
5. (Recommended) Attach a **Persistent Disk** (1 GB) mounted at `/var/data` so your SQLite database, encrypted sessions, templates, and logs survive redeploys.

### Environment Variables (Set in Render Dashboard)

| Variable | Required | Recommended Value | Description |
| --- | --- | --- | --- |
| `APP_ENV` | Yes | `production` | Runtime environment label |
| `PYTHON_VERSION` | Recommended | `3.12.8` | Stable Python runtime on Render |
| `SECRET_KEY` | Yes | Random 64-char hex | Flask session signing key |
| `ENCRYPTION_KEY` | Yes | Random secret/Fernet key | Encrypts stored Instagram session IDs |
| `PANEL_PASSWORD` | Recommended | Strong password | Protects the web panel with `/login` |
| `SESSION_COOKIE_SECURE` | Yes (HTTPS) | `1` | Marks session cookie HTTPS-only |
| `DATA_DIR` | Yes (with Disk) | `/var/data` | Persistent storage folder for `panel.db` |
| `MIN_INTERVAL_SECONDS` | Optional | `30` | Hard minimum message interval floor |
| `DEFAULT_INTERVAL_SECONDS` | Optional | `60` | Default interval for new tasks |
| `MAX_MESSAGES_PER_TASK` | Optional | `100` | Hard cap per task run |
| `MAX_GROUPS_FETCH` | Optional | `50` | Max conversations requested per fetch |
| `REQUEST_TIMEOUT_SECONDS` | Optional | `30` | Instagrapi HTTP timeout |
| `SOCKETIO_CORS_ALLOWED_ORIGINS` | Optional | `*` or your Render URL | Allowed Socket.IO origins |

---

## Troubleshooting: "Your email may not be secure" / Challenge Errors

If Instagram displays **"Your email may not be secure"** or Instagrapi raises a `ChallengeRequired` / `AccountContactPointRequired` / `TwoFactorRequired` error:

1. Open the **official Instagram mobile app** on your phone.
2. Go to **Settings → Accounts Center → Personal details → Contact info**.
3. Confirm your email address is verified and remove any outdated or unrecognized emails.
4. Change your email password (and enable 2FA on your email provider) if prompted, then enable **Two-Factor Authentication** on Instagram.
5. Complete any pending security prompts in the official app until your feed and Direct inbox load normally.
6. Generate a fresh `sessionid` and reconnect the account on the **Accounts** page.

This application does **not** bypass, spoof, or evade Instagram email/security verification checks.

---

## Notes on Production Hosting

- Render **Free** tier instances sleep after inactivity and have an ephemeral filesystem (no persistent disk). Background tasks will stop when the instance sleeps and local SQLite data resets on restart. For continuous tasks and persisted encrypted sessions, use a **Starter** plan (or higher) with a Persistent Disk mounted at `/var/data`.
- Keep `ENCRYPTION_KEY` constant across restarts/deploys; changing it prevents decryption of previously stored session IDs.
