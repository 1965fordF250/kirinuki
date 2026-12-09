"""Sample clips and a sample song for "Try it with sample clips", drawn by ffmpeg on demand.

Nothing is shipped with the app: three short "gameplay" clips (a ball rises and flies into
the goal with a flash and a crowd roar) and a 120 BPM track with a clear drop are generated
into the data folder the first time someone asks, which takes a few seconds.
"""
import os

from . import system

CLIPS = 3
CLIP_LEN = 9.0
SONG_LEN = 44.0
DROP = 16.0
COLORS = [("0x0b1a3a", "0x1e6bff", "0x2ad1ff"), ("0x2a0b3a", "0xff3d6e", "0xffb347"),
          ("0x06281a", "0x18c37e", "0xd7ff4a")]


def folder():
    p = os.path.join(system.data_dir(), "demo")
    os.makedirs(p, exist_ok=True)
    return p


def _ass(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("[Script Info]\nScriptType: v4.00+\nPlayResX: 720\nPlayResY: 1280\n\n[V4+ Styles]\n"
                 "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                 "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
                 "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                 "Style: D,Arial Black,54,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,"
                 "4,0,8,0,0,90,1\n\n[Events]\n"
                 "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                 f"Dialogue: 0,0:00:00.00,0:00:30.00,D,,0,0,0,,{text}\n")


def make_clip(i, out):
    g = 5.0 + 0.4 * i                              # the goal moment
    c0, c1, c2 = COLORS[i % len(COLORS)]
    work = os.path.dirname(out)
    _ass(os.path.join(work, f"label{i}.ass"), f"SAMPLE CLIP {i + 1}")
    ball_y = f"H*0.78-(H*0.62)*min(1,t/{g})"
    ball_x = f"(W-90)/2+170*sin(t*1.7+{i})*max(0,min(1,({g}-t)/2))"
    bg = (f"gradients=s=720x1280:c0={c0}:c1={c1}:c2={c2}:n=3:speed=0.02:r=30:d={CLIP_LEN}"
          if system.has_filter("gradients") else f"color=c={c1}:s=720x1280:r=30:d={CLIP_LEN}")
    label = f"ass=filename=label{i}.ass," if system.has_filter("ass") else ""
    video = (f"{bg}[bg];color=c=white:s=90x90:r=30:d={CLIP_LEN}[ball];"
             f"[bg][ball]overlay=x='{ball_x}':y='{ball_y}':eval=frame,"
             f"drawbox=x=150:y=60:w=420:h=120:color=white@0.85:t=8,"
             f"eq=brightness='0.55*max(0,1-(t-{g})*2.5)*gte(t,{g})':eval=frame,"
             f"{label}format=yuv420p")
    audio = (f"aevalsrc='(random(0)-0.5)*(0.10+0.85*gte(t,{g})*exp(-(t-{g})*0.45))"
             f"+0.7*sin(2*PI*65*t)*exp(-(t-{g})*7)*gte(t,{g})':s=48000:d={CLIP_LEN}")
    p = _run_in(work, [system.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i", video,
                       "-f", "lavfi", "-i", audio, "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                       "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", out])
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("Couldn't make the sample clips: " + (p.stderr or "")[-300:])


def make_song(out):
    m = "mod(t,0.5)"
    after = f"gte(t,{DROP})"
    kick = f"sin(2*PI*(48+90*exp(-{m}*28))*{m})*exp(-{m}*8)"
    snare = f"(random(1)-0.5)*exp(-mod(t+0.5,1)*22)*{after}"
    hat = "(random(2)-0.5)*exp(-mod(t+0.25,0.5)*45)*0.5"
    bass = f"sin(2*PI*55*t)*(0.6+0.4*sin(2*PI*t))*{after}"
    pad = "(sin(2*PI*174.6*t)+sin(2*PI*220*t)+sin(2*PI*261.6*t))/3"
    rise = f"(random(3)-0.5)*max(0,(t-{DROP - 4})/4)*lt(t,{DROP})"
    expr = (f"0.9*{kick}*(0.45+0.55*{after})+0.35*{snare}+0.18*{hat}*{after}+0.22*{bass}"
            f"+0.08*{pad}+0.25*{rise}")
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"aevalsrc='{expr}':s=44100:d={SONG_LEN}", "-af", "alimiter=limit=0.9,afade=t=out:st=41:d=3",
                    "-c:a", "aac", "-b:a", "160k", out])
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("Couldn't make the sample song: " + (p.stderr or "")[-300:])


def _run_in(cwd, cmd):
    import subprocess
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=180, **system.no_window())


def ensure():
    """Paths of the sample clips and song, making them if needed: (clips, song)."""
    return make(folder())


def make(d):
    os.makedirs(d, exist_ok=True)
    clips = [os.path.join(d, f"Sample clip {i + 1}.mp4") for i in range(CLIPS)]
    song = os.path.join(d, "Sample song (120 BPM).m4a")
    for i, c in enumerate(clips):
        if not os.path.exists(c):
            make_clip(i, c)
    if not os.path.exists(song):
        make_song(song)
    return clips, song
