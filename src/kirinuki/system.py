"""Everything that differs between Windows, macOS and Linux lives here."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import webbrowser

from . import DATA_NAME

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
FROZEN = bool(getattr(sys, "frozen", False))
TOOL_NAMES = ("ffmpeg", "ffprobe")

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi", ".flv")
AUDIO_EXTS = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")
PROJECT_EXT = ".kirinuki"


# ------------------------------------------------------------------ locations
def data_dir():
    """Per-user folder for settings, logs, thumbnails and temporary work files.
    KIRINUKI_DATA_DIR overrides it (tests and development)."""
    if os.environ.get("KIRINUKI_DATA_DIR"):
        path = os.environ["KIRINUKI_DATA_DIR"]
        os.makedirs(path, exist_ok=True)
        return path
    if IS_WIN:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif IS_MAC:
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    path = os.path.join(base, DATA_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def resource_dir():
    """Folder holding bundled files (web page, tools) in a packaged build."""
    if FROZEN:
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def web_dir():
    return os.path.join(resource_dir(), "web")


def default_output_dir():
    for name in ("Movies", "Videos"):
        p = os.path.join(os.path.expanduser("~"), name)
        if os.path.isdir(p):
            return os.path.join(p, "Kirinuki")
    return os.path.join(os.path.expanduser("~"), "Kirinuki")


# ------------------------------------------------------------------ external tools
def _exe(name):
    return name + ".exe" if IS_WIN else name


def _candidate_dirs():
    dirs = []
    env = os.environ.get("KIRINUKI_TOOLS_DIR")
    if env:
        dirs.append(env)
    if FROZEN:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        dirs += [os.path.join(exe_dir, "tools"),                                 # Windows build
                 os.path.join(os.path.dirname(exe_dir), "Helpers", "tools"),     # macOS .app
                 os.path.join(resource_dir(), "tools")]
    dirs += (os.environ.get("PATH") or "").split(os.pathsep)
    if IS_MAC:
        dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"]
    elif IS_WIN:
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(os.path.join(local, "Microsoft", "WinGet", "Links"))
    else:
        dirs += ["/usr/bin", "/usr/local/bin"]
    seen, out = set(), []
    for d in dirs:
        if d and d not in seen:
            seen.add(d)
            out.append(d)
    return out


_tool_cache = {}


def find_tool(name):
    """Full path of ffmpeg / ffprobe, or None if it can't be found."""
    if name in _tool_cache:
        return _tool_cache[name]
    found = None
    for d in _candidate_dirs():
        p = os.path.join(d, _exe(name))
        if os.path.isfile(p) and os.access(p, os.X_OK):
            found = p
            break
    _tool_cache[name] = found
    return found


def tool(name):
    p = find_tool(name)
    if not p:
        raise RuntimeError(f"{name} was not found. Reinstall the app, or install FFmpeg.")
    return p


def missing_tools():
    return [n for n in TOOL_NAMES if not find_tool(n)]


_filters = None


def has_filter(name):
    """Is this ffmpeg filter in the ffmpeg we use? (Homebrew's build has no `ass`, for one.)"""
    global _filters
    if _filters is None:
        try:
            out = run([tool("ffmpeg"), "-hide_banner", "-filters"]).stdout
            _filters = {line.split()[1] for line in out.splitlines() if len(line.split()) > 2}
        except Exception:  # noqa: BLE001
            _filters = set()
    return name in _filters


# ------------------------------------------------------------------ processes
def no_window():
    """Keep Windows from flashing a console window for every ffmpeg call."""
    if IS_WIN:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {"creationflags": subprocess.CREATE_NO_WINDOW, "startupinfo": si}
    return {}


def run(cmd, binary=False, timeout=None):
    """Run a command, capturing output. Text output is decoded as UTF-8."""
    kw = dict(capture_output=True, stdin=subprocess.DEVNULL, timeout=timeout, **no_window())
    if not binary:
        kw.update(text=True, encoding="utf-8", errors="replace")
    return subprocess.run(cmd, **kw)


def spawn_detached(cmd):
    """Start a process that keeps running after this one exits."""
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if IS_WIN:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kw["start_new_session"] = True
    subprocess.Popen(cmd, **kw)


# ------------------------------------------------------------------ desktop integration
def open_url(url):
    webbrowser.open(url)


def app_browser():
    """A Chromium browser that can show the app in its own window (--app), or None."""
    if IS_MAC:
        names = ["Google Chrome", "Microsoft Edge", "Brave Browser", "Chromium", "Vivaldi"]
        for base in ("/Applications", os.path.expanduser("~/Applications")):
            for n in names:
                p = os.path.join(base, n + ".app", "Contents", "MacOS", n)
                if os.path.isfile(p):
                    return p
        return None
    if IS_WIN:
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        rels = [("Microsoft", "Edge", "Application", "msedge.exe"), ("Google", "Chrome", "Application", "chrome.exe"),
                ("BraveSoftware", "Brave-Browser", "Application", "brave.exe")]
        for rel in rels:
            for r in roots:
                if r and os.path.isfile(os.path.join(r, *rel)):
                    return os.path.join(r, *rel)
        return None
    for n in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(n)
        if p:
            return p
    return None


def open_app_window(url, geom=None):
    """Open the app in a window of its own (no tabs or address bar) at its last size,
    falling back to the default browser."""
    exe = app_browser()
    if not exe:
        return open_url(url)
    geom = geom or {}
    w, h = int(geom.get("w") or 1320), int(geom.get("h") or 900)
    args = [exe, f"--app={url}&app=1", f"--window-size={max(900, w)},{max(640, h)}"]
    if geom.get("x") is not None and geom.get("y") is not None:
        args.append(f"--window-position={int(geom['x'])},{int(geom['y'])}")
    try:
        spawn_detached(args)
    except OSError:
        open_url(url)


def reveal(path):
    """Show a file (selected) or folder in Finder / Explorer / the file manager."""
    if IS_WIN:
        if os.path.isfile(path):
            subprocess.run(["explorer", "/select,", os.path.normpath(path)], check=False)
        else:
            os.startfile(path)  # noqa: S606 - opening a local folder the user chose
    elif IS_MAC:
        subprocess.run(["open", "-R", path] if os.path.isfile(path) else ["open", path], check=False)
    else:
        subprocess.run(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)], check=False)


def _osa(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def pick(kind, prompt, start=None):
    """Native file dialog.

    kind: "clips" (several videos), "song" (one audio file), "image", "project" (open),
    "save-project" (save dialog) or "folder".
    Returns a list of paths (empty if cancelled).
    """
    start = start if start and os.path.isdir(start) else None
    if IS_MAC:
        loc = f' default location (POSIX file "{_osa(start)}")' if start else ""
        if kind == "save-project":
            script = (f'POSIX path of (choose file name with prompt "{_osa(prompt)}" '
                      f'default name "Kirinuki project{PROJECT_EXT}"{loc})')
            p = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True)
            path = p.stdout.strip() if p.returncode == 0 else ""
            if path and not path.lower().endswith(PROJECT_EXT):
                path += PROJECT_EXT
            return [path] if path else []
        if kind == "folder":
            script = f'POSIX path of (choose folder with prompt "{_osa(prompt)}"{loc})'
        else:
            exts = {"clips": VIDEO_EXTS, "image": IMAGE_EXTS, "project": (PROJECT_EXT,)}.get(kind, AUDIO_EXTS)
            types = ", ".join(f'"{e[1:]}"' for e in exts)
            multi = " with multiple selections allowed" if kind == "clips" else ""
            script = (f'set picked to (choose file with prompt "{_osa(prompt)}" of type {{{types}}}'
                      f'{loc}{multi})\n'
                      'if class of picked is list then\n'
                      '  set out to ""\n'
                      '  repeat with f in picked\n'
                      '    set out to out & POSIX path of f & linefeed\n'
                      '  end repeat\n'
                      '  return out\n'
                      'else\n'
                      '  return POSIX path of picked\n'
                      'end if')
        p = subprocess.run(["osascript", "-e", "activate", "-e", script], capture_output=True, text=True)
        if p.returncode != 0:
            return []
        paths = [x.strip() for x in p.stdout.splitlines() if x.strip()]
        return [x.rstrip("/") or "/" for x in paths]
    # Windows / Linux: show a Tk dialog in a separate process (Tk wants the main thread).
    fd, out = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        cmd = [sys.executable] if FROZEN else [sys.executable, "-m", "kirinuki"]
        cmd += ["--pick", kind, prompt, start or "", out]
        env = dict(os.environ)
        if not FROZEN:
            src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
        subprocess.run(cmd, env=env, **no_window())
        with open(out, encoding="utf-8") as fh:
            data = fh.read().strip()
        return [os.path.normpath(p) for p in json.loads(data)] if data else []
    except (OSError, ValueError):
        return []
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


def pick_dialog_main(kind, prompt, start, out_file):
    """Entry point for the helper process started by pick()."""
    paths = []
    try:
        if IS_WIN:
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:  # noqa: BLE001 - cosmetic only
                pass
        import tkinter
        from tkinter import filedialog
        root = tkinter.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if kind == "folder":
            p = filedialog.askdirectory(parent=root, title=prompt, initialdir=start or None, mustexist=True)
            paths = [p] if p else []
        elif kind == "clips":
            pat = " ".join("*" + e for e in VIDEO_EXTS)
            paths = list(filedialog.askopenfilenames(parent=root, title=prompt, initialdir=start or None,
                                                     filetypes=[("Videos", pat), ("All files", "*.*")]))
        elif kind == "save-project":
            p = filedialog.asksaveasfilename(parent=root, title=prompt, initialdir=start or None,
                                             defaultextension=PROJECT_EXT, initialfile="Kirinuki project" + PROJECT_EXT,
                                             filetypes=[("Kirinuki project", "*" + PROJECT_EXT)])
            paths = [p] if p else []
        elif kind in ("image", "project"):
            pat = " ".join("*" + e for e in (IMAGE_EXTS if kind == "image" else (PROJECT_EXT,)))
            label = "Images" if kind == "image" else "Kirinuki projects"
            p = filedialog.askopenfilename(parent=root, title=prompt, initialdir=start or None,
                                           filetypes=[(label, pat), ("All files", "*.*")])
            paths = [p] if p else []
        else:
            pat = " ".join("*" + e for e in AUDIO_EXTS)
            p = filedialog.askopenfilename(parent=root, title=prompt, initialdir=start or None,
                                           filetypes=[("Audio", pat), ("All files", "*.*")])
            paths = [p] if p else []
        root.destroy()
    except Exception:  # noqa: BLE001 - no GUI available: fall back to zenity on Linux
        if not IS_WIN and shutil.which("zenity"):
            args = ["zenity", "--file-selection", f"--title={prompt}"]
            if kind == "folder":
                args.append("--directory")
            elif kind == "clips":
                args += ["--multiple", "--separator=\n"]
            elif kind == "save-project":
                args += ["--save", "--confirm-overwrite", f"--filename=Kirinuki project{PROJECT_EXT}"]
            p = subprocess.run(args, capture_output=True, text=True)
            paths = [x for x in p.stdout.splitlines() if x.strip()] if p.returncode == 0 else []
    with open(out_file, "w", encoding="utf-8") as fh:
        json.dump(paths, fh)

