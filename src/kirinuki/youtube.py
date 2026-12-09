"""Upload a finished Short straight to YouTube.

Sign-in is Google's OAuth flow for desktop apps: the browser opens Google's consent page,
Google sends the browser back to this app's local server (http://127.0.0.1:<port>/) with a one-time
code, and the app swaps it (with a PKCE verifier) for tokens. Only the refresh token is kept,
in the data folder, readable by this user alone. Uploads use YouTube's resumable upload API
in 8 MB pieces, so progress can be shown and a dropped connection doesn't restart the file.

It needs an OAuth client of the "Desktop app" type from a Google Cloud project with the
YouTube Data API v3 enabled, as the JSON file the Cloud console downloads. It is looked for:
  1. at the path in the KIRINUKI_YOUTUBE_CLIENT environment variable,
  2. as youtube_client.json in the app's resources (the release build writes it there from
     the YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET repository secrets; it is git-ignored in
     src/kirinuki/ for running from source).
It is kept out of the public source code on purpose. Without one, the upload buttons stay hidden.
"""
import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, system

log = logging.getLogger("kirinuki")
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
CHANNEL_URL = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CHUNK = 8 * 1024 * 1024

_pending = {}                  # state -> {verifier, redirect}
_token = {"access": None, "expires": 0}
uploads = {}                   # upload id -> {state, progress, url, error, title}
_lock = threading.Lock()


def client():
    """(client_id, client_secret) of the Google OAuth client, or (None, None)."""
    for path in (os.environ.get("KIRINUKI_YOUTUBE_CLIENT"),
                 os.path.join(system.resource_dir(), "youtube_client.json")):
        if path and os.path.isfile(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            data = data.get("installed") or data.get("web") or data
            if data.get("client_id"):
                return data["client_id"], data.get("client_secret")
    return None, None


def configured():
    return bool(client()[0])


def _account_file():
    return os.path.join(system.data_dir(), "youtube.json")


def _load():
    try:
        with open(_account_file(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save(data):
    p = _account_file()
    fd = os.open(p + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(p + ".tmp", p)


def status():
    acct = _load()
    return {"configured": configured(), "connected": bool(acct.get("refresh_token")),
            "expired": bool(acct.get("expired")) and not acct.get("refresh_token"),
            "channel": acct.get("channel"), "uploads": {k: v for k, v in uploads.items()}}


EXPIRED = ("Your YouTube sign-in has ended (Google ends sign-ins for apps in testing after "
           "7 days). Connect your channel again.")


def _expire():
    """Google no longer accepts the saved sign-in: forget it, so the app asks to connect again."""
    acct = _load()
    _save({"channel": acct.get("channel"), "expired": True})
    _token.update(access=None, expires=0)


def verify():
    """Check the saved sign-in still works (one token refresh). Offline counts as still connected."""
    if _load().get("refresh_token"):
        try:
            access_token()
        except ValueError:
            pass                                 # _expire() already ran
        except Exception as e:  # noqa: BLE001 - offline: can't tell, keep it
            log.info("YouTube sign-in check skipped: %s", e)
    return status()


def _post(url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded",
                                                          "User-Agent": f"Kirinuki/{__version__}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def connect_url(base):
    """Start sign-in: returns the Google consent URL (the caller opens it)."""
    cid, _ = client()
    if not cid:
        raise ValueError("YouTube upload isn't set up in this build.")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    st = secrets.token_urlsafe(16)
    redirect = base.rstrip("/") + "/"
    _pending[st] = {"verifier": verifier, "redirect": redirect, "at": time.time()}
    q = {"client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
         "code_challenge": challenge, "code_challenge_method": "S256", "access_type": "offline",
         "prompt": "consent", "state": st}
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


def finish_connect(query):
    """Handle Google's redirect. Returns (ok, message) for the page shown in the browser."""
    st = (query.get("state") or [""])[0]
    p = _pending.pop(st, None)
    if not p or time.time() - p["at"] > 900:
        return False, "This sign-in link has expired. Start again from Kirinuki."
    if query.get("error"):
        return False, "Sign-in was cancelled."
    cid, secret = client()
    try:
        tok = _post(TOKEN_URL, {"client_id": cid, "client_secret": secret or "", "code": (query.get("code") or [""])[0],
                                "code_verifier": p["verifier"], "grant_type": "authorization_code",
                                "redirect_uri": p["redirect"]})
    except urllib.error.HTTPError as e:
        return False, f"Google refused the sign-in ({e.code})."
    if not tok.get("refresh_token"):
        return False, "Google didn't grant offline access. Try again."
    _token.update(access=tok.get("access_token"), expires=time.time() + int(tok.get("expires_in", 3000)) - 60)
    acct = {"refresh_token": tok["refresh_token"]}
    try:
        ch = _api_get(CHANNEL_URL)
        items = ch.get("items") or []
        if items:
            acct["channel"] = items[0]["snippet"]["title"]
    except Exception as e:  # noqa: BLE001
        log.info("channel lookup failed: %s", e)
    _save(acct)
    return True, f"Connected to {acct.get('channel') or 'your YouTube channel'}. You can close this tab."


def disconnect():
    acct = _load()
    if acct.get("refresh_token"):
        try:
            _post(REVOKE_URL, {"token": acct["refresh_token"]})
        except Exception:  # noqa: BLE001 - revoke is best effort
            pass
    try:
        os.remove(_account_file())
    except OSError:
        pass
    _token.update(access=None, expires=0)


def access_token():
    if _token["access"] and time.time() < _token["expires"]:
        return _token["access"]
    acct = _load()
    if not acct.get("refresh_token"):
        raise ValueError(EXPIRED if acct.get("expired") else "Connect your YouTube channel first.")
    cid, secret = client()
    try:
        tok = _post(TOKEN_URL, {"client_id": cid, "client_secret": secret or "",
                                "refresh_token": acct["refresh_token"], "grant_type": "refresh_token"})
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):                 # invalid_grant: expired, revoked or password changed
            _expire()
            raise ValueError(EXPIRED) from e
        raise
    _token.update(access=tok["access_token"], expires=time.time() + int(tok.get("expires_in", 3000)) - 60)
    return _token["access"]


def _api_get(url):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token()}",
                                               "User-Agent": f"Kirinuki/{__version__}"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def metadata(title, description, tags, privacy):
    title = (title or "").strip()[:100] or "My Short"
    desc = (description or "").strip()
    if "#shorts" not in (title + " " + desc).lower():
        desc = (desc + "\n\n#Shorts").strip()
    tags = [t.strip().lstrip("#") for t in (tags or []) if t and t.strip()][:30]
    if privacy not in ("private", "unlisted", "public"):
        privacy = "private"
    return {"snippet": {"title": title, "description": desc[:5000], "tags": tags, "categoryId": "20"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}


def start_upload(path, title, description, tags, privacy):
    if not os.path.isfile(path):
        raise ValueError("That video isn't there any more.")
    access_token()                                      # fail now if signed out
    uid = secrets.token_hex(6)
    uploads[uid] = {"state": "uploading", "progress": 0.0, "url": None, "error": None, "title": title}
    threading.Thread(target=_upload, args=(uid, path, metadata(title, description, tags, privacy)),
                     daemon=True).start()
    return uid


def _upload(uid, path, meta):
    u = uploads[uid]
    try:
        size = os.path.getsize(path)
        body = json.dumps(meta).encode()
        req = urllib.request.Request(
            UPLOAD_URL + "?uploadType=resumable&part=snippet,status", data=body, method="POST",
            headers={"Authorization": f"Bearer {access_token()}", "Content-Type": "application/json; charset=UTF-8",
                     "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size),
                     "User-Agent": f"Kirinuki/{__version__}"})
        with urllib.request.urlopen(req, timeout=30) as r:
            session = r.headers["Location"]
        sent, result, tries = 0, None, 0
        with open(path, "rb") as fh:
            while sent < size:
                fh.seek(sent)
                chunk = fh.read(CHUNK)
                end = sent + len(chunk) - 1
                put = urllib.request.Request(session, data=chunk, method="PUT", headers={
                    "Authorization": f"Bearer {access_token()}", "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {sent}-{end}/{size}", "User-Agent": f"Kirinuki/{__version__}"})
                try:
                    with urllib.request.urlopen(put, timeout=120) as r:
                        result = json.loads(r.read().decode("utf-8"))
                        sent = size
                except urllib.error.HTTPError as e:
                    if e.code == 308:                     # chunk stored, more to send
                        rng = e.headers.get("Range")
                        sent = int(rng.split("-")[1]) + 1 if rng else sent
                        tries = 0
                    elif e.code in (500, 502, 503, 504) and tries < 5:
                        tries += 1
                        time.sleep(2 ** tries)
                    else:
                        raise
                except (urllib.error.URLError, TimeoutError, ConnectionError):
                    if tries >= 5:
                        raise
                    tries += 1
                    time.sleep(2 ** tries)
                u["progress"] = min(0.999, sent / size)
        vid = (result or {}).get("id")
        u.update(state="done", progress=1.0, url=f"https://youtube.com/shorts/{vid}" if vid else None)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if isinstance(e, urllib.error.HTTPError):
            try:
                detail = json.loads(e.read().decode("utf-8"))["error"]["message"]
            except Exception:  # noqa: BLE001
                detail = e.reason
            msg = f"YouTube said: {detail}"
            if "quota" in str(detail).lower():
                msg = "YouTube's daily upload limit for Kirinuki is used up. Try again tomorrow."
        log.error("youtube upload failed: %s", msg)
        u.update(state="failed", error=msg)
