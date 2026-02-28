import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
FILES_DIR = DATA_DIR / "files"
DB_PATH = DATA_DIR / "filedrop.db"
TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"

SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-in-production")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK_URL", "")
BASE_URL = os.environ.get("BASE_URL", "http://localhost:3000")

CHUNK_SIZE = 5 * 1024 * 1024  # 5MB chunks
MAX_UPLOAD_SIZE = 3 * 1024 * 1024 * 1024  # 3GB
