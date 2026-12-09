# Kirinuki

**Turn gaming clips into beat-synced vertical Shorts.** Pick your clips and a song;
Kirinuki finds the big moment in every clip (a goal, a kill, a clutch) and the drop in the
song, and cuts them together so every moment lands on the beat. Free, for Windows and Mac. Runs only on your computer.

*Kirinuki* (切り抜き, "cut-out") is the Japanese word for highlight clips cut from a stream.

- **Montage** of many clips, cut every 4, 8 or 16 beats, the drop hitting on the first goal.
- **One Short per clip**, each with the drop on its goal.
- **Enhance only**: each clip kept as it is, just cleaned up, colour graded and sharpened.
- **Game packs** for Rocket League, Counter-Strike 2, Valorant, Call of Duty, Apex Legends,
  Deadlock, Fortnite and any other game: moment finding, text and a look tuned for each.
- **Several moments per clip**, each cut to its own beat. Shooters can also have the **kill feed**
  watched for kills, and the **voice chat** listened to for hype.
- **Find highlights** in long recordings, and **watch a folder** (OBS, ShadowPlay, Medal) so new
  clips show up on their own.
- **9:16 and 16:9 clips:** wide clips zoom to fill, fit over a blurred background, or put your
  **facecam on top** with the game below.
- **Effects you can turn on and off:** zoom, flash and shake on each moment, a punch-in, a speed
  ramp into slow-mo, an impact sound, and bleeped swearing.
- **Templates:** save your whole setup and use it again in one click.
- **Check every moment** in the built-in player and fix it with one key. Your times are remembered.
- Everything included: the downloads contain FFmpeg.

## Download

### [⬇ Download the latest version](https://github.com/1965fordF250/kirinuki/releases/latest)

That link opens the newest release. Scroll down to **Assets** and pick the file for your computer:

| Your computer | File to download |
|---|---|
| Windows 10 or 11 (64-bit) | [`Kirinuki-<version>-Windows-x64-Setup.exe`](https://github.com/1965fordF250/kirinuki/releases/latest) |
| Mac with Apple Silicon (M1 or newer) | [`Kirinuki-<version>-macOS-arm64.dmg`](https://github.com/1965fordF250/kirinuki/releases/latest) |
| Mac with an Intel processor | [`Kirinuki-<version>-macOS-x86_64.dmg`](https://github.com/1965fordF250/kirinuki/releases/latest) |

Not sure which Mac you have? Click the Apple menu → **About This Mac**: "Chip: Apple M…" means Apple Silicon,
"Processor: Intel" means Intel.

### First launch (one-time)

The downloads aren't code-signed yet, so your computer will ask you to confirm the first time.

**Windows:** if SmartScreen says *"Windows protected your PC"*, click **More info**, then
**Run anyway**. The installer doesn't need administrator rights.

**macOS:** open the disk image and drag **Kirinuki** onto **Applications**, then open it.
If macOS says it can't verify the app, open **System Settings → Privacy & Security**, scroll
down and click **Open Anyway** next to the Kirinuki message.

## How to use it

1. Open **Kirinuki**. It opens as a page in your web browser (or its own window, see
   Settings); nothing is uploaded. The first time, a short tour shows you around, and
   **Try it with sample clips** loads three made-up clips and a song to play with.
2. Pick your **game**, then **Add clips…**, or drop video files anywhere on the window. Drag
   (or Alt+↑/↓) to reorder. **⚙ Detection** next to the game turns on the kill feed and voice chat;
   **📂 Watch folder** adds new clips by themselves as they're saved. A recording longer than two
   minutes gets a **Find highlights** button.
3. Click each clip and check the big-moment marker. If it's off, scrub to the moment and press
   **Set goal here** (or **Set play here**) or **G**. **M** marks another moment in the same clip.
   **I** and **O** trim the clip's start and end. Clips with a ⚠ are the ones the app was least
   sure about. Add text ("1v3 CLUTCH") to pop up on the moment.
4. **Choose song…**. The beat and the drop are found for you. Click the waveform to move the
   drop (that picks which part of the song plays), and **Hear the drop** to check it.
5. In **Style**, pick **Montage**, **One Short per clip** or **Enhance only**, a **look** (or
   make your own) and where you're **posting** (**Look & format**); any **title**, **captions**
   or **channel name / logo** (**Text**); and the effects and volumes (**Effects & sound**).
   **Templates ▾** saves all of it for next time.
6. Press **▶ Quick preview** (P) to see the edit in seconds, then **Render**. Renders queue
   up, so you can keep editing; a sound and a notification tell you when they're done.

Everything you've rendered is in **History**, with **Edit again** to bring back the edit
behind it. **Project ▸ Save** keeps an edit as a `.kirinuki` file. Every change can be
undone (⌘Z / Ctrl+Z). Press **?** for all keyboard shortcuts.

The montage plan above the Render button shows each clip's slot and where its goal lands.
If the song is too short for your clips, one-click fixes are offered.

**About music:** commercial songs can get Content ID claims on YouTube; Kirinuki warns you
when a song looks like a released track. Royalty-free music is the safe choice for
monetized Shorts.

**Captions** are made on your computer by [whisper.cpp](https://github.com/ggml-org/whisper.cpp).
The speech model (60 MB) is downloaded the first time you turn on captions, swear bleeping
or voice-chat listening.

## Run from source

Needs Python 3.9+ and FFmpeg (a build with libass for text; the one `packaging/fetch_tools.py`
downloads has it). Captions need `pip install pywhispercpp`.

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

### Updates

The **Update** button reads this repository's newest published release (`UPDATE_REPO` in
`src/kirinuki/__init__.py`), checks the download against `SHA256SUMS.txt`, installs it and
reopens Kirinuki. Releases start as drafts; users only see an update once you click
**Publish** on the draft.

### YouTube upload

Uploading needs an OAuth client of the **Desktop app** type from a Google Cloud project with
the YouTube Data API v3 enabled. It is kept out of the source code:

- **Release builds:** add the repository secrets `YOUTUBE_CLIENT_ID` and
  `YOUTUBE_CLIENT_SECRET`; the build writes them into the app.
- **From source:** save the downloaded JSON as `src/kirinuki/youtube_client.json` (git-ignored),
  or point the `KIRINUKI_YOUTUBE_CLIENT` environment variable at it.

Without one, the upload buttons are hidden. Until Google verifies the project and YouTube
audits it, videos uploaded through it are locked to **private**, and the project's daily
quota (10,000 units, about 6 uploads) is shared by everyone using the app.

## Project layout

| Path | What it is |
|---|---|
| `src/kirinuki/engine.py` | Probing clips, goal detection, beat-synced planning, ffmpeg rendering |
| `src/kirinuki/beats.py` | Tempo, beats and drop detection (numpy only) |
| `src/kirinuki/games.py` | Game packs, finding moments (sound, kill feed, voice chat) and highlights in long recordings |
| `src/kirinuki/server.py` | Local web server the page talks to (127.0.0.1 only, per-launch token), render queue, history, projects |
| `src/kirinuki/captions.py` | Speech-to-text for captions (whisper.cpp) |
| `src/kirinuki/updater.py` | Update check and one-click install |
| `src/kirinuki/youtube.py` | YouTube sign-in and resumable upload |
| `src/kirinuki/demo.py` | The sample clips and song |
| `src/kirinuki/web/index.html` | The whole user interface |
| `packaging/` | PyInstaller spec, FFmpeg download pins, icon, macOS disk image, Windows installer |
| `legacy/` | The original command-line scripts (include optional Whisper captions) |

## License

GPL-3.0-or-later. Includes FFmpeg (GPL-3.0); see `THIRD_PARTY_NOTICES.md`.
