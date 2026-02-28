import secrets
import bcrypt

# In-memory session store: token -> username
_sessions: dict[str, str] = {}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    _sessions[token] = username
    return token


def get_session_user(token: str) -> str | None:
    return _sessions.get(token)


def destroy_session(token: str):
    _sessions.pop(token, None)
