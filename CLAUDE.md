# FileDrop

Secure file-sharing web app. Create download/upload shares with optional access codes, expiration, and Discord notifications.

## Tech Stack

- **Backend**: FastAPI (Python 3.13), Uvicorn, SQLite
- **Frontend**: Jinja2 templates, Tailwind CSS (CDN), vanilla JS
- **Auth**: bcrypt password hashing, in-memory session tokens (auth.py)
- **Uploads**: Chunked (5MB chunks, 3GB max) via upload.js
- **Notifications**: Per-user Discord webhooks (discord.py), rate-limited

## Project Structure

```
main.py          # FastAPI app — routes, auth helpers, startup
database.py      # SQLite schema, all DB queries
config.py        # Environment config (reads .env)
auth.py          # Password hashing, session store
discord.py       # Discord webhook notifications
static/          # style.css, upload.js
templates/       # Jinja2 — base.html, login.html, error.html
  admin/         # dashboard, share_form, share_detail, users, user_form, profile
  public/        # landing, access_code, download, upload
data/            # SQLite DB, uploaded files (gitignored)
```

## User Management

- **Roles**: admin (full access + user management) and editor (own shares only)
- **Bootstrap**: On fresh DB, a default admin/admin account is created (is_bootstrap=1). Creating the first real user deletes the bootstrap account.
- Editors only see/manage shares where `created_by` matches their username
- Admins see all shares and can manage users at `/admin/users`
- Each user can set a Discord webhook URL in their profile (`/admin/profile`) for notifications
- `discord.py` functions take `webhook_url` as a parameter; `_get_share_webhook(share)` in main.py looks up the share owner's URL

## Key Patterns

- All routes use `require_auth()` or `require_admin()` which return the full user dict
- `can_access_share(user, share)` gates editor access to own shares
- Shares have a `created_by` column tracking which user created them
- `list_shares(username, role)` filters by ownership for editors
- DB connections are opened/closed per operation (no connection pooling)
- Uploaded files stored as UUID filenames in `data/files/{share_id}/`

## Deployment

- **Service**: `filedrop.service` — Uvicorn on `127.0.0.1:3000`, single worker
- **Reverse proxy**: Caddy on port 80
- **Tunnel**: Cloudflare Tunnel → `share.533233.xyz`
- **Config**: `.env` file (SECRET_KEY, BASE_URL)

## Running Locally

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # edit with your values
uvicorn main:app --reload --port 3000
```

## Common Tasks

- **Restart**: `sudo systemctl restart filedrop.service`
- **Logs**: `journalctl -u filedrop.service -f`
- **Reset DB**: Delete `data/filedrop.db`, restart — bootstrap user recreated
