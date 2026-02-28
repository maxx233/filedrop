import httpx
from datetime import datetime, timezone

from config import DISCORD_WEBHOOK_URL


def _should_notify(share: dict, event_type: str) -> bool:
    """Rate limit: first visit always notifies. Downloads/uploads notify at most once per hour."""
    if not DISCORD_WEBHOOK_URL:
        return False

    if event_type == "visit" and not share["notified_visit"]:
        return True

    if event_type in ("download", "upload"):
        last = share.get("last_notification_at")
        if not last:
            return True
        last_dt = datetime.fromisoformat(last)
        now = datetime.now(timezone.utc)
        return (now - last_dt).total_seconds() >= 3600

    return False


def send_notification(share: dict, event_type: str, detail: str = ""):
    if not _should_notify(share, event_type):
        return False

    recipient = share.get("recipient") or "Unknown"
    share_type = share["type"]
    share_id = share["id"]

    emoji = {"visit": "\U0001f440", "download": "\U0001f4e5", "upload": "\U0001f4e4"}.get(event_type, "\U0001f514")

    message = f"{emoji} **FileDrop {event_type.title()}**\n"
    message += f"Share: `{share_id}` ({share_type}) — {recipient}\n"
    if detail:
        message += f"{detail}\n"

    try:
        httpx.post(DISCORD_WEBHOOK_URL, json={"content": message}, timeout=5)
    except Exception:
        pass

    return True
