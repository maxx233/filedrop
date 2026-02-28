import os
import uuid
import shutil
import zipfile
import io
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    HTMLResponse, RedirectResponse, StreamingResponse, FileResponse, JSONResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

import config
import database
import auth
import discord

# --- App setup ---

app = FastAPI(docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(config.STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(config.TEMPLATES_DIR))

# Ensure directories exist
config.FILES_DIR.mkdir(parents=True, exist_ok=True)

ERROR_META = {
    404: ("Not Found", "The page or share you're looking for doesn't exist.", "?"),
    410: ("Expired", "This share has expired and is no longer available.", "!"),
    403: ("Access Denied", "You don't have permission to view this page.", "!"),
}


@app.exception_handler(StarletteHTTPException)
def custom_http_error(request: Request, exc: StarletteHTTPException):
    # Let redirects pass through
    if 300 <= exc.status_code < 400:
        return RedirectResponse(exc.headers.get("Location", "/"), status_code=exc.status_code)
    # JSON endpoints stay JSON
    if request.url.path.startswith("/admin/shares/") and request.url.path.endswith(("/upload/init", "/upload/chunk", "/upload/complete")):
        return JSONResponse({"detail": str(exc.detail)}, status_code=exc.status_code)
    if request.url.path.startswith("/s/") and request.url.path.count("/") > 2:
        return JSONResponse({"detail": str(exc.detail)}, status_code=exc.status_code)
    title, message, icon = ERROR_META.get(exc.status_code, ("Error", str(exc.detail), "!"))
    if exc.detail and str(exc.detail) not in (title, f"{exc.status_code}: {title}"):
        message = str(exc.detail)
    return templates.TemplateResponse("error.html", {
        "request": request, "title": title, "message": message, "icon": icon,
    }, status_code=exc.status_code)


@app.on_event("startup")
def startup():
    database.init_db()
    pw_hash = auth.hash_password("admin")
    database.seed_bootstrap(pw_hash)
    _cleanup_temp_chunks()


def _cleanup_temp_chunks():
    """Remove abandoned chunk temp dirs on startup."""
    tmp_dir = config.DATA_DIR / "chunks"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, ignore_errors=True)


# --- Auth helpers ---

def get_current_user(request: Request) -> dict | None:
    """Return the full user dict (with role) or None."""
    token = request.cookies.get("session")
    if not token:
        return None
    username = auth.get_session_user(token)
    if not username:
        return None
    return database.get_user_by_username(username)


def require_auth(request: Request) -> dict:
    """Require any authenticated user. Returns user dict."""
    user = get_current_user(request)
    if not user:
        raise HTTPException(status_code=303, headers={"Location": "/login"})
    return user


def require_admin(request: Request) -> dict:
    """Require an admin user. Returns user dict."""
    user = require_auth(request)
    if user["role"] != "admin":
        raise HTTPException(403, "Admin access required")
    return user


def can_access_share(user: dict, share: dict) -> bool:
    """Check if a user can access a share (admins always, editors only their own)."""
    if user["role"] == "admin":
        return True
    return share.get("created_by") == user["username"]


def _get_share_webhook(share: dict) -> str:
    """Look up the Discord webhook URL for the user who created a share."""
    created_by = share.get("created_by")
    if not created_by:
        return ""
    owner = database.get_user_by_username(created_by)
    if not owner:
        return ""
    return owner.get("discord_webhook_url", "")


# --- Shared helpers ---

def is_expired(share: dict) -> bool:
    if not share.get("expires_at"):
        return False
    try:
        exp = datetime.fromisoformat(share["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > exp
    except ValueError:
        return False


def has_access(request: Request, share: dict) -> bool:
    if not share.get("access_code_hash"):
        return True
    cookie = request.cookies.get(f"access_{share['id']}")
    return cookie == "granted"


def format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1048576:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1073741824:
        return f"{size_bytes / 1048576:.1f} MB"
    else:
        return f"{size_bytes / 1073741824:.2f} GB"


DEFAULT_TZ = "America/New_York"


def parse_expires(expires_at: str, tz_name: str) -> str | None:
    """Convert a naive datetime-local string + timezone name to UTC ISO string."""
    if not expires_at:
        return None
    try:
        naive = datetime.fromisoformat(expires_at)
        tz = ZoneInfo(tz_name) if tz_name else ZoneInfo(DEFAULT_TZ)
        local = naive.replace(tzinfo=tz)
        return local.astimezone(timezone.utc).isoformat()
    except Exception:
        return None


def expires_to_local(expires_at: str | None, tz_name: str = DEFAULT_TZ) -> tuple[str, str]:
    """Convert a UTC ISO expires_at back to (local datetime-local string, tz_name) for the form."""
    if not expires_at:
        return ("", tz_name)
    try:
        utc_dt = datetime.fromisoformat(expires_at)
        if utc_dt.tzinfo is None:
            utc_dt = utc_dt.replace(tzinfo=timezone.utc)
        tz = ZoneInfo(tz_name)
        local_dt = utc_dt.astimezone(tz)
        return (local_dt.strftime("%Y-%m-%dT%H:%M"), tz_name)
    except Exception:
        return (expires_at[:16] if expires_at else "", tz_name)


# --- Auth routes ---

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if get_current_user(request):
        return RedirectResponse("/admin", status_code=303)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@app.post("/login", response_class=HTMLResponse)
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    user = database.get_user_by_username(username)
    if not user or not auth.verify_password(password, user["password_hash"]):
        return templates.TemplateResponse("login.html", {"request": request, "error": "Invalid credentials"})
    token = auth.create_session(username)
    response = RedirectResponse("/admin", status_code=303)
    response.set_cookie("session", token, httponly=True, samesite="lax", max_age=86400 * 7)
    return response


@app.post("/logout")
def logout(request: Request):
    token = request.cookies.get("session")
    if token:
        auth.destroy_session(token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie("session")
    return response


# --- Admin dashboard ---

@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request):
    user = require_auth(request)
    shares = database.list_shares(username=user["username"], role=user["role"])
    for s in shares:
        s["file_count"] = database.get_share_file_count(s["id"])
    is_bootstrap = bool(user.get("is_bootstrap"))
    return templates.TemplateResponse("admin/dashboard.html", {
        "request": request, "shares": shares, "user": user, "is_bootstrap": is_bootstrap,
    })


# --- User management routes (admin only) ---

@app.get("/admin/users", response_class=HTMLResponse)
def admin_users(request: Request):
    user = require_admin(request)
    users = database.list_users()
    return templates.TemplateResponse("admin/users.html", {
        "request": request, "users": users, "user": user,
    })


@app.get("/admin/users/new", response_class=HTMLResponse)
def admin_new_user(request: Request):
    user = require_admin(request)
    return templates.TemplateResponse("admin/user_form.html", {
        "request": request, "user": user, "edit_user": None, "error": None,
    })


@app.post("/admin/users", response_class=HTMLResponse)
def admin_create_user(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    role: str = Form("editor"),
    discord_webhook_url: str = Form(""),
):
    user = require_admin(request)
    username = username.strip().lower()
    if not username:
        return templates.TemplateResponse("admin/user_form.html", {
            "request": request, "user": user, "edit_user": None, "error": "Username is required",
        })
    if role not in ("admin", "editor"):
        role = "editor"
    existing = database.get_user_by_username(username)
    if existing:
        return templates.TemplateResponse("admin/user_form.html", {
            "request": request, "user": user, "edit_user": None, "error": "Username already exists",
        })
    pw_hash = auth.hash_password(password)
    database.create_user(username, pw_hash, role, discord_webhook_url=discord_webhook_url.strip())
    return RedirectResponse("/admin/users", status_code=303)


@app.get("/admin/users/{user_id}/edit", response_class=HTMLResponse)
def admin_edit_user(request: Request, user_id: int):
    user = require_admin(request)
    edit_user = database.get_user(user_id)
    if not edit_user or edit_user["is_bootstrap"]:
        raise HTTPException(404)
    return templates.TemplateResponse("admin/user_form.html", {
        "request": request, "user": user, "edit_user": edit_user, "error": None,
    })


@app.post("/admin/users/{user_id}", response_class=HTMLResponse)
def admin_update_user(
    request: Request,
    user_id: int,
    username: str = Form(...),
    password: str = Form(""),
    role: str = Form("editor"),
    discord_webhook_url: str = Form(""),
):
    user = require_admin(request)
    edit_user = database.get_user(user_id)
    if not edit_user or edit_user["is_bootstrap"]:
        raise HTTPException(404)
    username = username.strip().lower()
    if role not in ("admin", "editor"):
        role = "editor"
    # Check username conflict
    existing = database.get_user_by_username(username)
    if existing and existing["id"] != user_id:
        return templates.TemplateResponse("admin/user_form.html", {
            "request": request, "user": user, "edit_user": edit_user, "error": "Username already taken",
        })
    pw_hash = auth.hash_password(password) if password else None
    database.update_user(user_id, username=username, password_hash=pw_hash, role=role,
                         discord_webhook_url=discord_webhook_url.strip())
    return RedirectResponse("/admin/users", status_code=303)


@app.post("/admin/users/{user_id}/delete")
def admin_delete_user(request: Request, user_id: int):
    require_admin(request)
    if not database.delete_user(user_id):
        raise HTTPException(400, "Cannot delete the last admin user")
    return RedirectResponse("/admin/users", status_code=303)


# --- Profile routes ---

@app.get("/admin/profile", response_class=HTMLResponse)
def admin_profile(request: Request):
    user = require_auth(request)
    return templates.TemplateResponse("admin/profile.html", {
        "request": request, "user": user, "success": None, "error": None,
    })


@app.post("/admin/profile", response_class=HTMLResponse)
def admin_profile_update(
    request: Request,
    password: str = Form(""),
    discord_webhook_url: str = Form(""),
):
    user = require_auth(request)
    pw_hash = auth.hash_password(password) if password else None
    database.update_user(user["id"], password_hash=pw_hash,
                         discord_webhook_url=discord_webhook_url.strip())
    # Re-fetch user to show updated values
    user = database.get_user(user["id"])
    return templates.TemplateResponse("admin/profile.html", {
        "request": request, "user": user, "success": "Profile updated", "error": None,
    })


# --- Share routes ---

@app.get("/admin/shares/new", response_class=HTMLResponse)
def admin_new_share(request: Request):
    user = require_auth(request)
    return templates.TemplateResponse("admin/share_form.html", {"request": request, "user": user})


@app.post("/admin/shares")
def admin_create_share(
    request: Request,
    share_id: str = Form(""),
    type: str = Form(...),
    recipient: str = Form(""),
    description: str = Form(""),
    access_code: str = Form(""),
    expires_at: str = Form(""),
    expires_tz: str = Form(DEFAULT_TZ),
):
    user = require_auth(request)
    code_hash = auth.hash_password(access_code) if access_code else None
    exp = parse_expires(expires_at, expires_tz)
    sid = share_id.strip() if share_id.strip() else None

    try:
        new_id = database.create_share(sid, type, recipient, description, code_hash, exp, created_by=user["username"])
    except Exception:
        raise HTTPException(400, "Share ID already exists or invalid")

    # Create file directory for this share
    share_dir = config.FILES_DIR / new_id
    share_dir.mkdir(parents=True, exist_ok=True)

    return RedirectResponse(f"/admin/shares/{new_id}", status_code=303)


@app.get("/admin/shares/{share_id}", response_class=HTMLResponse)
def admin_share_detail(request: Request, share_id: str, sort: str = "name"):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404, "Share not found")
    if not can_access_share(user, share):
        raise HTTPException(403)
    files = database.list_files(share_id)
    if sort == "time":
        files.sort(key=lambda f: f["uploaded_at"], reverse=True)
    else:
        files.sort(key=lambda f: (f["filename"].lower(), f["uploaded_at"]))
    exp_local, exp_tz = expires_to_local(share.get("expires_at"))
    return templates.TemplateResponse("admin/share_detail.html", {
        "request": request, "share": share, "files": files,
        "base_url": config.BASE_URL, "sort": sort,
        "expires_local": exp_local, "expires_tz": exp_tz, "user": user,
    })


@app.post("/admin/shares/{share_id}")
def admin_update_share(
    request: Request,
    share_id: str,
    recipient: str = Form(""),
    description: str = Form(""),
    access_code: str = Form(""),
    expires_at: str = Form(""),
    expires_tz: str = Form(DEFAULT_TZ),
):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    code_hash = auth.hash_password(access_code) if access_code else None
    exp = parse_expires(expires_at, expires_tz)
    database.update_share(share_id, recipient, description, code_hash, exp)
    return RedirectResponse(f"/admin/shares/{share_id}", status_code=303)


@app.post("/admin/shares/{share_id}/delete")
def admin_delete_share(request: Request, share_id: str):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    # Delete files from disk
    share_dir = config.FILES_DIR / share_id
    if share_dir.exists():
        shutil.rmtree(share_dir)
    database.delete_share(share_id)
    return RedirectResponse("/admin", status_code=303)


@app.post("/admin/shares/{share_id}/upload/init")
def admin_upload_init(request: Request, share_id: str):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    upload_id = str(uuid.uuid4())
    chunk_dir = config.DATA_DIR / "chunks" / upload_id
    chunk_dir.mkdir(parents=True, exist_ok=True)
    return JSONResponse({"upload_id": upload_id})


@app.post("/admin/shares/{share_id}/upload/chunk")
async def admin_upload_chunk(request: Request, share_id: str):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    form = await request.form()
    upload_id = form.get("upload_id")
    chunk_index = form.get("chunk_index")
    chunk_file = form.get("chunk")
    if not upload_id or chunk_index is None or not chunk_file:
        raise HTTPException(400)
    chunk_dir = config.DATA_DIR / "chunks" / str(upload_id)
    if not chunk_dir.exists():
        raise HTTPException(400, "Invalid upload_id")
    content = await chunk_file.read()
    with open(chunk_dir / str(chunk_index), "wb") as f:
        f.write(content)
    return JSONResponse({"status": "ok"})


@app.post("/admin/shares/{share_id}/upload/complete")
async def admin_upload_complete(request: Request, share_id: str):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    body = await request.json()
    upload_id = body.get("upload_id")
    filename = body.get("filename", "unnamed")
    total_chunks = body.get("total_chunks", 0)
    if not upload_id:
        raise HTTPException(400)
    chunk_dir = config.DATA_DIR / "chunks" / upload_id
    if not chunk_dir.exists():
        raise HTTPException(400, "Invalid upload_id")
    share_dir = config.FILES_DIR / share_id
    share_dir.mkdir(parents=True, exist_ok=True)
    stored = str(uuid.uuid4())
    dest = share_dir / stored
    total_size = 0
    with open(dest, "wb") as out:
        for i in range(int(total_chunks)):
            chunk_path = chunk_dir / str(i)
            if not chunk_path.exists():
                dest.unlink(missing_ok=True)
                raise HTTPException(400, f"Missing chunk {i}")
            data = chunk_path.read_bytes()
            out.write(data)
            total_size += len(data)
    shutil.rmtree(chunk_dir, ignore_errors=True)
    file_id = database.add_file(share_id, filename, stored, total_size)
    return JSONResponse({"status": "ok", "file_id": file_id, "size": total_size})


@app.post("/admin/shares/{share_id}/files/{file_id}/delete")
def admin_delete_file(request: Request, share_id: str, file_id: int):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    file_rec = database.get_file(file_id)
    if not file_rec or file_rec["share_id"] != share_id:
        raise HTTPException(404)
    # Delete from disk
    path = config.FILES_DIR / share_id / file_rec["stored_filename"]
    if path.exists():
        path.unlink()
    database.delete_file(file_id)
    return RedirectResponse(f"/admin/shares/{share_id}", status_code=303)


# --- Public routes ---

@app.get("/s/{share_id}", response_class=HTMLResponse)
def public_share(request: Request, share_id: str):
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404, "Share not found")
    if is_expired(share):
        raise HTTPException(410, "This share has expired")

    # Check access code
    if not has_access(request, share):
        return templates.TemplateResponse("public/access_code.html", {
            "request": request, "share_id": share_id, "error": None,
        })

    # Notify on first visit
    if not share["notified_visit"]:
        webhook = _get_share_webhook(share)
        notified = discord.send_notification(webhook, share, "visit")
        if notified:
            database.mark_share_visited(share_id)

    files = database.list_files(share_id)

    if share["type"] == "download":
        return templates.TemplateResponse("public/download.html", {
            "request": request, "share": share, "files": files,
        })
    else:
        return templates.TemplateResponse("public/upload.html", {
            "request": request, "share": share, "files": files,
        })


@app.post("/s/{share_id}/verify")
def verify_access_code(request: Request, share_id: str, access_code: str = Form(...)):
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)

    if not share.get("access_code_hash") or auth.verify_password(access_code, share["access_code_hash"]):
        response = RedirectResponse(f"/s/{share_id}", status_code=303)
        response.set_cookie(f"access_{share_id}", "granted", httponly=True, samesite="lax", max_age=86400)
        return response

    return templates.TemplateResponse("public/access_code.html", {
        "request": request, "share_id": share_id, "error": "Invalid access code",
    })


@app.get("/admin/shares/{share_id}/download")
def admin_download(request: Request, share_id: str, file_id: int | None = None):
    user = require_auth(request)
    share = database.get_share(share_id)
    if not share:
        raise HTTPException(404)
    if not can_access_share(user, share):
        raise HTTPException(403)
    return _serve_download(share, file_id)


@app.get("/s/{share_id}/download")
def public_download(request: Request, share_id: str, file_id: int | None = None):
    share = database.get_share(share_id)
    if not share or share["type"] != "download":
        raise HTTPException(404)
    if is_expired(share):
        raise HTTPException(410)
    if not has_access(request, share):
        raise HTTPException(403)

    # Notify
    webhook = _get_share_webhook(share)
    notified = discord.send_notification(webhook, share, "download")
    if notified:
        database.update_share_notification_time(share_id)

    return _serve_download(share, file_id)


def _serve_download(share: dict, file_id: int | None = None):
    share_id = share["id"]
    files = database.list_files(share_id)
    if not files:
        raise HTTPException(404, "No files available")

    # Single file download
    if file_id is not None:
        file_rec = next((f for f in files if f["id"] == file_id), None)
        if not file_rec:
            raise HTTPException(404)
        path = config.FILES_DIR / share_id / file_rec["stored_filename"]
        return FileResponse(path, filename=file_rec["filename"], media_type="application/octet-stream")

    # Single file in share — download directly
    if len(files) == 1:
        file_rec = files[0]
        path = config.FILES_DIR / share_id / file_rec["stored_filename"]
        return FileResponse(path, filename=file_rec["filename"], media_type="application/octet-stream")

    # Multiple files — streaming zip (no compression)
    def generate_zip():
        with tempfile.SpooledTemporaryFile(max_size=10 * 1024 * 1024) as tmp:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as zf:
                for file_rec in files:
                    file_path = config.FILES_DIR / share_id / file_rec["stored_filename"]
                    zf.write(file_path, file_rec["filename"])
            tmp.seek(0)
            while chunk := tmp.read(65536):
                yield chunk

    if share["type"] == "download":
        label = share.get("created_by") or share_id
    else:
        label = share.get("recipient") or share_id
    zip_name = f"Files from {label}.zip"
    return StreamingResponse(
        generate_zip(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


# --- Chunked upload endpoints ---

@app.post("/s/{share_id}/upload/init")
def upload_init(request: Request, share_id: str):
    share = database.get_share(share_id)
    if not share or share["type"] != "upload":
        raise HTTPException(404)
    if is_expired(share):
        raise HTTPException(410)
    if not has_access(request, share):
        raise HTTPException(403)

    upload_id = str(uuid.uuid4())
    chunk_dir = config.DATA_DIR / "chunks" / upload_id
    chunk_dir.mkdir(parents=True, exist_ok=True)

    return JSONResponse({"upload_id": upload_id})


@app.post("/s/{share_id}/upload/chunk")
async def upload_chunk(
    request: Request,
    share_id: str,
):
    share = database.get_share(share_id)
    if not share or share["type"] != "upload":
        raise HTTPException(404)
    if is_expired(share):
        raise HTTPException(410)
    if not has_access(request, share):
        raise HTTPException(403)

    form = await request.form()
    upload_id = form.get("upload_id")
    chunk_index = form.get("chunk_index")
    chunk_file = form.get("chunk")

    if not upload_id or chunk_index is None or not chunk_file:
        raise HTTPException(400, "Missing upload_id, chunk_index, or chunk data")

    chunk_dir = config.DATA_DIR / "chunks" / str(upload_id)
    if not chunk_dir.exists():
        raise HTTPException(400, "Invalid upload_id")

    chunk_path = chunk_dir / str(chunk_index)
    content = await chunk_file.read()
    with open(chunk_path, "wb") as f:
        f.write(content)

    return JSONResponse({"status": "ok"})


@app.post("/s/{share_id}/upload/complete")
async def upload_complete(request: Request, share_id: str):
    share = database.get_share(share_id)
    if not share or share["type"] != "upload":
        raise HTTPException(404)
    if is_expired(share):
        raise HTTPException(410)
    if not has_access(request, share):
        raise HTTPException(403)

    body = await request.json()
    upload_id = body.get("upload_id")
    filename = body.get("filename", "unnamed")
    total_chunks = body.get("total_chunks", 0)

    if not upload_id:
        raise HTTPException(400, "Missing upload_id")

    chunk_dir = config.DATA_DIR / "chunks" / upload_id
    if not chunk_dir.exists():
        raise HTTPException(400, "Invalid upload_id")

    # Reassemble chunks
    share_dir = config.FILES_DIR / share_id
    share_dir.mkdir(parents=True, exist_ok=True)
    stored = str(uuid.uuid4())
    dest = share_dir / stored
    total_size = 0

    with open(dest, "wb") as out:
        for i in range(int(total_chunks)):
            chunk_path = chunk_dir / str(i)
            if not chunk_path.exists():
                dest.unlink(missing_ok=True)
                raise HTTPException(400, f"Missing chunk {i}")
            data = chunk_path.read_bytes()
            out.write(data)
            total_size += len(data)

    # Clean up chunks
    shutil.rmtree(chunk_dir, ignore_errors=True)

    # Save to DB
    file_id = database.add_file(share_id, filename, stored, total_size)

    # Notify
    webhook = _get_share_webhook(share)
    share_link = f"{config.BASE_URL}/admin/shares/{share_id}"
    detail = f"File: {filename} ({format_size(total_size)})\n[View share]({share_link})"
    notified = discord.send_notification(webhook, share, "upload", detail)
    if notified:
        database.update_share_notification_time(share_id)

    return JSONResponse({"status": "ok", "file_id": file_id, "size": total_size})


# --- Root / landing ---

@app.get("/", response_class=HTMLResponse)
def root(request: Request):
    return templates.TemplateResponse("public/landing.html", {"request": request})


@app.post("/go", response_class=HTMLResponse)
def go_to_share(share_id: str = Form(...)):
    sid = share_id.strip()
    if sid:
        return RedirectResponse(f"/s/{sid}", status_code=303)
    return RedirectResponse("/", status_code=303)
