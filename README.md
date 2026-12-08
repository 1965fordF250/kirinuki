# Kirinuki

**Turn gaming clips into beat-synced vertical Shorts.** Pick your clips and a song;
Kirinuki finds the goal in every clip and the drop in the song, and cuts them together
so every goal lands on the beat. Free, for Windows and Mac. Runs only on your computer.

*Kirinuki* (切り抜き, "cut-out") is the Japanese word for highlight clips cut from a stream.

- **Montage** of many clips, cut every 4, 8 or 16 beats, the drop hitting on the first goal.
- **One Short per clip**, each with the drop on its goal.
- **Enhance only**: each clip kept as it is, just cleaned up, colour graded and sharpened.
- **Rocket League look:** punchy colour and contrast, zoom punch, flash and shake on the goal.
  Or a clean look for other games.
- **9:16 and 16:9 clips:** wide clips zoom to fill or fit over a blurred background.
- **Check every goal** in the built-in player and fix it with one key. Your times are remembered.
- Everything included: the downloads contain FFmpeg.

## Download

Get the latest version from the Releases page of this repository:

| Your computer | Download |
|---|---|
| Windows 10 or 11 (64-bit) | `Kirinuki-<version>-Windows-x64-Setup.exe` |
| Mac with Apple Silicon (M1 or newer) | `Kirinuki-<version>-macOS-arm64.dmg` |
| Mac with an Intel processor | `Kirinuki-<version>-macOS-x86_64.dmg` |

### First launch (one-time)

The downloads aren't code-signed yet, so your computer will ask you to confirm the first time.

**Windows:** if SmartScreen says *"Windows protected your PC"*, click **More info**, then
**Run anyway**. The installer doesn't need administrator rights.

**macOS:** open the disk image and drag **Kirinuki** onto **Applications**, then open it.
If macOS says it can't verify the app, open **System Settings → Privacy & Security**, scroll
down and click **Open Anyway** next to the Kirinuki message.

## How to use it

1. Open **Kirinuki**. It opens as a page in your web browser; nothing is uploaded.
2. **Add clips…** and pick your clips. Drag to reorder them.
3. Click each clip and check the **goal** marker. If it's off, scrub to the moment the ball
   goes in (or the save touch) and press **Set goal here** or **G**. Clips with a ⚠ are the
   ones the app was least sure about.
4. **Choose song…**. The beat and the drop are found for you. Click the waveform to move the
   drop, and **Hear the drop** to check it.
5. Pick **Montage** or **One Short per clip**, the look, and how often to cut.
6. Press **Render**. Use **Quick draft** to check timing fast, then **Final**.

The montage plan above the Render button shows each clip's slot and where its goal lands.
If a clip has too little footage before or after its goal, its goal moves to another beat,
and anything left to fix is listed under the plan.

**About music:** commercial songs can get Content ID claims on YouTube. Royalty-free music
is the safe choice for monetized Shorts.

## Run from source

Needs Python 3.9+ and FFmpeg.

```bash
python3 -m pip install -r requirements.txt
cd src && python3 -m kirinuki
```

`python3 -m kirinuki --self-test` makes test clips and a test song and checks the whole
pipeline. `python3 -m pytest` runs the unit tests.

## Build the installers

Installers are built by GitHub Actions (`.github/workflows/release.yml`): push a tag like
`v0.1.0` matching `__version__` in `src/kirinuki/__init__.py` (with a matching
`CHANGELOG.md` section) and a draft release is created with the Windows installer and both
Mac disk images. To build the Mac app locally:

```bash
python3 -m pip install -r requirements-build.txt
python3 packaging/fetch_tools.py --target auto --dest build/tools
python3 packaging/make_icon.py build
pyinstaller --noconfirm --clean --distpath dist --workpath build/pyi packaging/kirinuki.spec
packaging/macos/make_dmg.sh 0.1.0 arm64
```

## Project layout

| Path | What it is |
|---|---|
| `src/kirinuki/engine.py` | Probing clips, goal detection, beat-synced planning, ffmpeg rendering |
| `src/kirinuki/beats.py` | Tempo, beats and drop detection (numpy only) |
| `src/kirinuki/server.py` | Local web server the page talks to (127.0.0.1 only, per-launch token) |
| `src/kirinuki/web/index.html` | The whole user interface |
| `packaging/` | PyInstaller spec, FFmpeg download pins, icon, macOS disk image, Windows installer |
| `legacy/` | The original command-line scripts (include optional Whisper captions) |

## License

GPL-3.0-or-later. Includes FFmpeg (GPL-3.0); see `THIRD_PARTY_NOTICES.md`.
