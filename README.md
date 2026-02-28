# FileDrop

A self-hosted file sharing app. Create secure download and upload links with optional access codes, expiration dates, and Discord notifications.

## Features

- **Download shares** — upload files and generate a link for recipients to download
- **Upload shares** — generate a link where others can send you files
- **Access codes** — optionally protect shares with a password
- **Expiration** — shares can auto-expire at a specified date/time (timezone-aware)
- **Chunked uploads** — reliable uploads up to 3GB with progress tracking
- **Multi-user** — admin and editor roles; editors only see their own shares
- **Discord notifications** — each user can set their own webhook URL to get notified when someone visits, downloads, or uploads (rate-limited)
- **ZIP downloads** — download all files in a share as a single ZIP
- **Bootstrap admin** — fresh installs start with a default admin/admin account that auto-disables when you create a real user

## Requirements

- Python 3.11+
- No external database — uses SQLite

## Installation

```bash
git clone https://github.com/yourusername/filedrop.git
cd filedrop
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Edit .env with your SECRET_KEY and BASE_URL
```

## Running

```bash
# Development
uvicorn main:app --reload --port <port number, ex:3000>

# Production
uvicorn main:app --host <IP addr/hostname, ex: 127.0.0.1> --port <port number, ex:3000> --workers 1
```

On first run, the database and data directories are created automatically. Log in with `admin` / `admin`, then create a real user account to disable the default one.

## Configuration

All configuration is via environment variables (`.env` file):

| Variable | Description | Default |
|---|---|---|
| `SECRET_KEY` | Session signing key | `change-me-in-production` |
| `BASE_URL` | Public URL for share links | `http://localhost:3000` |

Discord webhook URLs are configured per-user in the profile settings, not in `.env`.

## Production Deployment

FileDrop uses **Uvicorn** as the ASGI app server and **Caddy** as a reverse proxy for HTTPS.

### 1. Uvicorn (app server)

Uvicorn is included in `requirements.txt`. Run it as a systemd service so it starts on boot and restarts on failure.

Create `/etc/systemd/system/filedrop.service`:

```ini
[Unit]
Description=FileDrop File Sharing App
After=network.target

[Service]
User=your-user
WorkingDirectory=/path/to/filedrop
ExecStart=/path/to/filedrop/venv/bin/uvicorn main:app --host 127.0.0.1 --port 3000 --workers 1
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl enable --now filedrop.service
```

Uvicorn listens on `127.0.0.1:3000` (localhost only) — Caddy handles external traffic.

### 2. Caddy (reverse proxy + HTTPS)

[Caddy](https://caddyserver.com/docs/install) automatically provisions and renews TLS certificates via Let's Encrypt.

Install Caddy ([instructions](https://caddyserver.com/docs/install)), then edit `/etc/caddy/Caddyfile`:

```
your-domain.com {
    reverse_proxy localhost:3000
}
```

```bash
sudo systemctl reload caddy
```

That's it — Caddy handles HTTPS, certificate renewal, and proxying to Uvicorn. If you don't have a domain, you can use `:80` instead for plain HTTP:

```
:80 {
    reverse_proxy localhost:3000
}
```

## User Roles

- **Admin** — full access: manage all shares, manage users
- **Editor** — can create and manage their own shares only; no user management

## Usage

1. Log in at `/login`
2. Create a share from the dashboard (download or upload type)
3. Send the public link (`/s/{share_id}`) to the recipient
4. Optionally set a Discord webhook URL in your profile for notifications

## License

MIT
