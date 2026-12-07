"""Instant phone notifications through Firebase Cloud Messaging (HTTP v1).

Switched on by FIREBASE_CREDENTIALS: the path of the Firebase service-account JSON file (or the JSON itself).
Without it nothing is sent and the apps keep checking for notifications every few minutes.
Every new Notification is pushed to the recipient's phones as a data message; the app shows it in the phone's
notification panel and opens it when tapped.
"""
import json
import logging
import threading
import time
import urllib.error
import urllib.request

from django.conf import settings
from django.db import transaction

log = logging.getLogger(__name__)
_token = {"value": "", "expires": 0.0}
_lock = threading.Lock()
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"


def credentials():
    raw = (getattr(settings, "FIREBASE_CREDENTIALS", "") or "").strip()
    if not raw:
        return None
    try:
        if raw.startswith("{"):
            return json.loads(raw)
        with open(raw, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        log.warning("Firebase credentials could not be read: %s", exc)
        return None


def enabled():
    return credentials() is not None


def _access_token(creds):
    """OAuth access token from the service account (signed JWT exchanged at Google), cached until it expires."""
    import jwt

    with _lock:
        if _token["value"] and _token["expires"] - 60 > time.time():
            return _token["value"]
        now = int(time.time())
        uri = creds.get("token_uri") or "https://oauth2.googleapis.com/token"
        assertion = jwt.encode({"iss": creds["client_email"], "scope": SCOPE, "aud": uri, "iat": now, "exp": now + 3600},
                               creds["private_key"], algorithm="RS256")
        body = f"grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion={assertion}".encode()
        req = urllib.request.Request(uri, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.load(resp)
        _token.update(value=data["access_token"], expires=time.time() + int(data.get("expires_in", 3600)))
        return _token["value"]


def message_for(token, n):
    """A high-priority data message, so the app shows it itself (also when the app is closed)."""
    return {"message": {
        "token": token,
        "data": {"kind": "notification", "id": str(n.pk), "user": n.recipient.username, "title": n.title[:200], "body": (n.body or "")[:1000],
                 "created_at": n.created_at.isoformat() if n.created_at else ""},
        "android": {"priority": "HIGH", "ttl": "86400s"},
    }}


def send_to_device(creds, device, n):
    """Send one message. Returns False when Firebase says the token is no longer valid."""
    url = f"https://fcm.googleapis.com/v1/projects/{creds['project_id']}/messages:send"
    req = urllib.request.Request(url, data=json.dumps(message_for(device.token, n)).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {_access_token(creds)}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10):
            return True
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        if exc.code == 404 or "UNREGISTERED" in detail or ("INVALID_ARGUMENT" in detail and "token" in detail.lower()):
            return False
        log.warning("Firebase push failed (%s): %s", exc.code, detail)
        return True


def push_notification(notification_id):
    from .models import DeviceToken, Notification

    creds = credentials()
    if creds is None:
        return 0
    n = Notification.objects.filter(pk=notification_id).select_related("recipient").first()
    if n is None:
        return 0
    sent = 0
    for device in DeviceToken.objects.filter(user_id=n.recipient_id):
        try:
            if send_to_device(creds, device, n):
                sent += 1
            else:
                device.delete()
        except Exception as exc:  # noqa: BLE001 - a failed push must never break the action that caused it
            log.warning("Firebase push error: %s", exc)
    return sent


def schedule(notification):
    """After the transaction commits, push in the background so the person's request is not delayed."""
    if not enabled():
        return
    pk = notification.pk
    if getattr(settings, "FIREBASE_PUSH_SYNC", False):
        transaction.on_commit(lambda: push_notification(pk))
    else:
        transaction.on_commit(lambda: threading.Thread(target=push_notification, args=(pk,), daemon=True).start())
