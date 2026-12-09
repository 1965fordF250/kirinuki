"""Updates: find a newer release, download the right installer, check it, install it, reopen.

Releases are read from the public GitHub repository in UPDATE_REPO (see __init__.py). Each
release carries the installers and a SHA256SUMS.txt; a download is only ever run if its
checksum matches.

Installing:
  Windows  run the Setup .exe silently (/UPDATE=1 makes it reopen Kirinuki when done)
           and quit, so the installer can replace the files.
  macOS    copy Kirinuki.app out of the .dmg, then a small script waits for this process to
           end, swaps the new app in place of the old one and opens it. If the app's folder
           isn't writable, the .dmg is opened instead so the person can drag it over.
  source   (running from a checkout) just opens the release page.
"""
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

from . import UPDATE_REPO, __version__, system

log = logging.getLogger("kirinuki")
CHECK_EVERY = 24 * 3600

state = {"available": None, "phase": "idle", "progress": 0.0, "error": None, "checked_at": None}
_lock = threading.Lock()


def version_tuple(v):
    parts = []
    for p in str(v).lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple((parts + [0, 0, 0])[:3])


def _get(url, accept="application/vnd.github+json", timeout=10):
    req = urllib.request.Request(url, headers={"User-Agent": f"Kirinuki/{__version__}", "Accept": accept})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def asset_suffix():
    if system.IS_WIN:
        return "-Windows-x64-Setup.exe"
    if system.IS_MAC:
        arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86_64"
        return f"-macOS-{arch}.dmg"
    return None


def pick_assets(release):
    """(installer asset, checksums asset) for this computer from a GitHub release dict."""
    suffix = asset_suffix()
    inst = sums = None
    for a in release.get("assets") or []:
        name = a.get("name", "")
        if suffix and name.endswith(suffix):
            inst = a
        elif name == "SHA256SUMS.txt":
            sums = a
    return inst, sums


def check(skip=None):
    """Ask GitHub for the newest release. Returns the update dict or None."""
    if not UPDATE_REPO:
        return None
    state["checked_at"] = time.time()
    try:
        data = json.loads(_get(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest").decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code != 404:                       # 404: nothing published yet, which is an answer
            log.info("update check skipped: %s", e)
            state["checked_at"] = time.time() - CHECK_EVERY + 3600     # try again in an hour
        return None
    except Exception as e:  # noqa: BLE001 - offline etc.
        log.info("update check skipped: %s", e)
        state["checked_at"] = time.time() - CHECK_EVERY + 3600
        return None
    latest = str(data.get("tag_name", "")).lstrip("vV")
    if not latest or version_tuple(latest) <= version_tuple(__version__):
        state["available"] = None
        return None
    inst, sums = pick_assets(data)
    upd = {"version": latest, "notes": (data.get("body") or "").strip()[:6000],
           "url": data.get("html_url") or f"https://github.com/{UPDATE_REPO}/releases/latest",
           "published": data.get("published_at"), "skipped": latest == skip,
           "installer": inst and {"name": inst["name"], "url": inst["browser_download_url"], "size": inst.get("size")},
           "sums": sums and sums["browser_download_url"],
           "can_install": bool(inst and sums and system.FROZEN)}
    state["available"] = upd
    return upd


def install(shutdown):
    """Download, verify and start installing the available update in the background."""
    upd = state["available"]
    if not upd:
        raise ValueError("There's no update to install.")
    if not upd["can_install"]:
        system.open_url(upd["url"])
        return {"opened": upd["url"]}
    with _lock:
        if state["phase"] in ("downloading", "verifying", "installing"):
            return {"ok": True}
        state.update(phase="downloading", progress=0.0, error=None)
    threading.Thread(target=_install, args=(upd, shutdown), daemon=True).start()
    return {"ok": True}


def _updates_dir():
    d = os.path.join(system.data_dir(), "updates")
    os.makedirs(d, exist_ok=True)
    return d


def _install(upd, shutdown):
    try:
        inst = upd["installer"]
        path = os.path.join(_updates_dir(), inst["name"])
        h = hashlib.sha256()
        req = urllib.request.Request(inst["url"], headers={"User-Agent": f"Kirinuki/{__version__}"})
        with urllib.request.urlopen(req, timeout=30) as r, open(path + ".part", "wb") as fh:
            total = int(r.headers.get("Content-Length") or inst.get("size") or 0)
            got = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if total:
                    state["progress"] = min(0.999, got / total)
        state["phase"] = "verifying"
        sums = _get(upd["sums"], accept="text/plain").decode("utf-8", "replace")
        want = expected_sha(sums, inst["name"])
        if not want or want != h.hexdigest():
            os.remove(path + ".part")
            raise ValueError("the download didn't match its checksum, so it wasn't installed. Try again.")
        os.replace(path + ".part", path)
        state.update(phase="installing", progress=1.0)
        if system.IS_WIN:
            _install_windows(path)
        elif system.IS_MAC:
            _install_mac(path)
        else:
            system.open_url(upd["url"])
            state["phase"] = "idle"
            return
        state["phase"] = "restarting"
        threading.Thread(target=lambda: (time.sleep(1.5), shutdown()), daemon=True).start()
    except Exception as e:  # noqa: BLE001
        log.error("update failed: %s", e)
        state.update(phase="error", error=f"Couldn't install the update: {e}")


def expected_sha(sums_text, name):
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name:
            return parts[0].lower()
    return None


def _install_windows(setup):
    system.spawn_detached([setup, "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/UPDATE=1"])


def app_bundle():
    """/Applications/Kirinuki.app for the running packaged app, else None."""
    p = os.path.abspath(sys.executable)
    while p and p != "/":
        if p.endswith(".app"):
            return p
        p = os.path.dirname(p)
    return None


def _install_mac(dmg):
    bundle = app_bundle()
    if not bundle or not os.access(os.path.dirname(bundle), os.W_OK):
        subprocess.run(["open", dmg], check=False)          # let the person drag it over
        return
    mnt = tempfile.mkdtemp(prefix="kirinuki-dmg-")
    staged = os.path.join(_updates_dir(), "Kirinuki.app")
    shutil.rmtree(staged, ignore_errors=True)
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", mnt, dmg], check=True,
                   capture_output=True)
    try:
        subprocess.run(["ditto", os.path.join(mnt, "Kirinuki.app"), staged], check=True, capture_output=True)
    finally:
        subprocess.run(["hdiutil", "detach", mnt, "-quiet"], check=False)
    script = os.path.join(_updates_dir(), "swap.sh")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(f"""#!/bin/sh
# Swap in the new Kirinuki once the old one has quit, then open it.
OLD={_sh(bundle)}
NEW={_sh(staged)}
for i in $(seq 1 120); do kill -0 {os.getpid()} 2>/dev/null || break; sleep 0.5; done
rm -rf "$OLD.old"
if mv "$OLD" "$OLD.old" && mv "$NEW" "$OLD"; then
  rm -rf "$OLD.old"
  xattr -dr com.apple.quarantine "$OLD" 2>/dev/null
else
  [ -d "$OLD" ] || mv "$OLD.old" "$OLD"
fi
open "$OLD"
""")
    os.chmod(script, 0o755)
    system.spawn_detached(["/bin/sh", script])


def _sh(s):
    return "'" + s.replace("'", "'\\''") + "'"
