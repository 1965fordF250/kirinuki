"""Download, verify and stage the FFmpeg builds bundled into the installers.

    python packaging/fetch_tools.py --target windows-x64   --dest build/tools
    python packaging/fetch_tools.py --target macos-arm64   --dest build/tools
    python packaging/fetch_tools.py --target macos-x86_64  --dest build/tools
    python packaging/fetch_tools.py --target auto          --dest build/tools   (this machine)
    python packaging/fetch_tools.py --target sources       --dest build/sources

Every download is checked against the sha256 in packaging/tools.json; a mismatch stops
the build. The staged folder contains ffmpeg, ffprobe, the license texts and VERSIONS.txt.
After staging, each tool is run once with -version to prove it works on this machine.
"""
import argparse
import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(ROOT, "build", "download-cache")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(entry):
    """Download (or reuse a cached copy) and verify the checksum. Returns the local path."""
    os.makedirs(CACHE, exist_ok=True)
    name = entry["sha256"][:12] + "-" + entry["url"].rstrip("/").split("/")[-1]
    path = os.path.join(CACHE, name)
    if os.path.exists(path) and sha256(path) == entry["sha256"]:
        print(f"  cached  {entry['url']}")
        return path
    print(f"  fetch   {entry['url']}")
    tmp = path + ".part"
    req = urllib.request.Request(entry["url"], headers={"User-Agent": "Kirinuki-build"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as out:
                shutil.copyfileobj(r, out, 1 << 20)
            break
        except OSError as e:
            if attempt == 2:
                raise SystemExit(f"download failed: {entry['url']}: {e}")
            print(f"  retry   ({e})")
    got = sha256(tmp)
    if got != entry["sha256"]:
        os.remove(tmp)
        raise SystemExit(f"CHECKSUM MISMATCH for {entry['url']}\n  expected {entry['sha256']}\n  got      {got}")
    os.replace(tmp, path)
    return path


def make_executable(path):
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def stage_windows(cfg, dest):
    lic = os.path.join(dest, "licenses")
    os.makedirs(lic, exist_ok=True)
    with zipfile.ZipFile(download(cfg["ffmpeg"])) as z:
        for n in z.namelist():
            base = n.split("/", 1)[-1]
            if base in ("bin/ffmpeg.exe", "bin/ffprobe.exe"):
                with z.open(n) as src, open(os.path.join(dest, os.path.basename(base)), "wb") as out:
                    shutil.copyfileobj(src, out)
            elif base == "LICENSE":
                with z.open(n) as src, open(os.path.join(lic, "FFmpeg-LICENSE.txt"), "wb") as out:
                    shutil.copyfileobj(src, out)


def stage_macos(cfg, dest):
    lic = os.path.join(dest, "licenses")
    os.makedirs(lic, exist_ok=True)
    for name in ("ffmpeg", "ffprobe"):
        with zipfile.ZipFile(download(cfg[name])) as z:
            with z.open(name) as src, open(os.path.join(dest, name), "wb") as out:
                shutil.copyfileobj(src, out)
        make_executable(os.path.join(dest, name))
        # downloaded files can carry the quarantine flag; the app bundle is signed later
        subprocess.run(["xattr", "-cr", os.path.join(dest, name)], check=False)
    # Martin Riedl's builds are configured with --enable-gpl --enable-version3: GPL-3.0
    shutil.copy2(os.path.join(ROOT, "LICENSE"), os.path.join(lic, "FFmpeg-LICENSE-GPL-3.0.txt"))


def verify(dest, target):
    """Run each staged tool once. Only possible when the target matches this machine."""
    if target != host_target():
        print(f"  (skipping run check: target {target} != host {host_target()})")
        return
    exe = ".exe" if target.startswith("windows") else ""
    for tool in ("ffmpeg", "ffprobe"):
        p = subprocess.run([os.path.join(dest, tool + exe), "-version"], capture_output=True,
                           text=True, errors="replace")
        first = (p.stdout or p.stderr).splitlines()[0] if (p.stdout or p.stderr) else ""
        if p.returncode != 0:
            raise SystemExit(f"{tool} does not run: exit {p.returncode}\n{p.stderr[-800:]}")
        print(f"  ok      {first}")
    # the filters and encoder Kirinuki depends on
    p = subprocess.run([os.path.join(dest, "ffmpeg" + exe), "-hide_banner", "-filters"],
                       capture_output=True, text=True, errors="replace")
    names = {line.split()[1] for line in p.stdout.splitlines() if len(line.split()) > 2}
    for f in ("zoompan", "curves", "colorbalance", "vignette", "loudnorm", "gblur", "tpad", "hqdn3d", "unsharp",
              "ass", "overlay", "colorchannelmixer", "noise", "rgbashift", "drawgrid", "drawbox", "gradients",
              "aevalsrc"):
        if f not in names:
            raise SystemExit(f"bundled ffmpeg lacks the {f} filter")
    p = subprocess.run([os.path.join(dest, "ffmpeg" + exe), "-hide_banner", "-encoders"],
                       capture_output=True, text=True, errors="replace")
    if "libx264" not in p.stdout:
        raise SystemExit("bundled ffmpeg lacks the libx264 encoder")
    print("  ok      required filters and libx264 present")


def host_target():
    m = platform.machine().lower()
    if sys.platform == "win32":
        return "windows-x64"
    if sys.platform == "darwin":
        return "macos-arm64" if m == "arm64" else "macos-x86_64"
    return "linux-" + m


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--dest", required=True)
    args = ap.parse_args()
    with open(os.path.join(HERE, "tools.json"), encoding="utf-8") as fh:
        cfg = json.load(fh)
    target = host_target() if args.target == "auto" else args.target
    dest = os.path.abspath(args.dest)
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    print(f"Staging {target} into {dest}")
    if target == "sources":
        for entry in cfg["sources"].values():
            shutil.copy2(download(entry), os.path.join(dest, entry["url"].split("/")[-1]))
        return
    if target not in cfg:
        raise SystemExit(f"unknown target {target}")
    if target.startswith("windows"):
        stage_windows(cfg[target], dest)
    else:
        stage_macos(cfg[target], dest)
    with open(os.path.join(dest, "VERSIONS.txt"), "w", encoding="utf-8") as fh:
        fh.write(f"FFmpeg {cfg['ffmpeg_version']} - built by {cfg[target]['ffmpeg']['builder']}\n")
        fh.write(f"  binary: {cfg[target]['ffmpeg']['url']}\n")
        fh.write(f"  source: {cfg['sources']['ffmpeg']['url']}\n")
    verify(dest, target)
    print("Done.")


if __name__ == "__main__":
    main()
