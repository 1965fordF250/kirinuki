# Changelog

## [0.2.0]

A big quality-of-life update.

**Faster and safer to edit**
- Faster renders: montage clips are rendered in parallel, and the final encode uses the
  graphics chip (Apple VideoToolbox, NVIDIA, Intel Quick Sync or AMD) when there is one,
  falling back to the CPU by itself.
- **Quick preview** (P): a small, fast version of the edit in a few seconds, with the
  TikTok / YouTube / Instagram safe zones shown on top.
- **Render queue:** keep working and queue more renders; each one starts when the last is done.
- **Undo and redo** for every edit (⌘Z / Ctrl+Z, ⇧⌘Z / Ctrl+Y).
- **Projects:** save, open and reopen recent `.kirinuki` projects.
- **Render history:** every Short you've made, with **Edit again** to bring back the clips,
  song and settings behind it.
- **Trim** each clip's start and end (I / O keys).
- Drop clips, songs, logo images or projects anywhere on the window.

**Make it look like yours**
- **Captions:** Shorts-style subtitles from voice chat or commentary, made on your computer
  (one-time 60 MB speech-model download). Optional swear-word hiding.
- **Title card**, **goal text** that pops up on the goal ("1v3 CLUTCH"), and your
  **channel name or logo** in a corner.
- New looks: **Valorant**, **Fortnite**, **Cinematic** and **VHS**, plus **your own looks**
  (contrast, colour, warmth, sharpening, grain, zoom, flash, shake).
- **Posting to** YouTube, TikTok or Reels: text is kept clear of each app's buttons, and you're
  warned when a video is longer than the app allows.
- Pick which part of the song plays by moving the drop, and hear it first.
- A warning when a song looks like a released (copyrighted) track that YouTube may claim.

**Easier to use**
- **Update button:** Kirinuki tells you when a new version is out and installs it for you.
- First-run walkthrough and **Try it with sample clips**.
- **Upload to YouTube** straight from Kirinuki (when the build is set up for it).
- A sound and a notification when a render finishes.
- Clearer error messages with one-click fixes ("Cut every 4 beats", "Move the drop earlier").
- Keyboard shortcut list (?), full keyboard use, and a bigger text option.
- Remembers your folders, and the window's size when Kirinuki runs in its own window.

## [0.1.0]

First version of the Kirinuki app.

- Import clips (Streamlabs, Twitch, YouTube; 9:16 or 16:9) and a song.
- The goal (or save, or big play) in each clip is found from the audio; check or fix it
  in the built-in player with **Set goal here** or the **G** key. Your times are remembered.
- The song's tempo, beats and drop are found automatically; click the waveform to move the drop.
- **Montage:** clips cut to the beat, every goal landing on a beat and the drop on the first goal.
  Cut every 4, 8 or 16 beats. Optional slow-mo per clip.
- **One Short per clip:** each clip with the song's drop on its goal.
- **Enhance only:** each clip kept as it is, just cleaned up (light denoise), colour graded,
  sharpened, scaled to 1080×1920 at 60 fps with levelled audio.
- Themes: Dark, Light and a high-contrast Blue gradient.
- Rocket League look (punchy colour, zoom punch, flash and shake on the goal) or a clean look.
- 16:9 clips: zoom to fill, or fit with a blurred background.
- Quick draft or final quality, 1080x1920 at 60 fps, loudness levelled for YouTube.
- Light and dark themes. Runs only on your computer.
