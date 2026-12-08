"""Built-in end-to-end test: makes synthetic clips and a song with ffmpeg, then checks
beat detection, goal detection and both render modes. Used by CI on the packaged app.

  kirinuki --self-test [report.txt]
"""
import os
import shutil
import tempfile
import time
import traceback

from . import APP_NAME, __version__, beats, engine, system


def _ff(args):
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-y"] + args)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-500:])


def make_clip(path, w, h, dur, boom_at):
    """Test pattern with quiet noise and a loud 2-second burst (the 'goal') at boom_at."""
    _ff(["-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=60:duration={dur}",
         "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.02:duration={dur}:sample_rate=48000",
         "-f", "lavfi", "-i", f"sine=frequency=180:duration=2:sample_rate=48000",
         "-filter_complex", f"[2:a]volume=6,adelay={int(boom_at * 1000)}|{int(boom_at * 1000)}[b];"
                            "[1:a][b]amix=inputs=2:duration=first:normalize=0[a]",
         "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-shortest", path])


def make_song(path, bpm=120.0, dur=40.0, drop=20.0):
    """Kick on every beat; quiet before the drop, loud with extra hits after it."""
    beat = 60.0 / bpm
    kick = "sin(2*PI*60*mod(t\\,{b}))*exp(-mod(t\\,{b})*25)".format(b=beat)
    hat = "0.3*sin(2*PI*5000*mod(t\\,{h}))*exp(-mod(t\\,{h})*80)".format(h=beat / 2)
    expr = f"({kick})*if(lt(t\\,{drop})\\,0.25\\,0.9)+({hat})*gte(t\\,{drop})"
    _ff(["-f", "lavfi", "-i", f"aevalsrc={expr}:s=44100:d={dur}", "-c:a", "libmp3lame", "-q:a", "4", path])


def run(report_path=None):
    lines = [f"{APP_NAME} {__version__} self-test  {time.strftime('%Y-%m-%d %H:%M:%S')}"]
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        ok = ok and bool(cond)
        lines.append(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))

    work = tempfile.mkdtemp(prefix="kirinuki-selftest-")
    try:
        missing = system.missing_tools()
        check("ffmpeg and ffprobe found", not missing,
              ", ".join(f"{n}={system.find_tool(n)}" for n in system.TOOL_NAMES))
        if missing:
            raise RuntimeError("tools missing")
        song = os.path.join(work, "song.mp3")
        make_song(song)
        an = beats.analyse(song)
        check("tempo detected", abs(an["bpm"] - 120) < 3, f"{an['bpm']} BPM")
        check("drop detected", abs(an["drop"] - 20.0) < 1.0, f"{an['drop']} s")

        clips = []
        for i, (w, h, boom) in enumerate([(540, 960, 3.0), (960, 540, 4.0), (540, 960, 2.5)]):
            p = os.path.join(work, f"clip{i}.mp4")
            make_clip(p, w, h, 7, boom)
            info = engine.probe(p)
            goal, conf = engine.detect_goal(p, info["duration"])
            check(f"goal found in clip {i + 1}", abs(goal + engine.REACTION_LAG - boom) < 0.4,
                  f"{goal:.2f}s + reaction lag vs {boom}s")
            clips.append({"path": p, "info": info, "goal": boom, "slow": i == 2})

        def no_cancel():
            return False

        out = os.path.join(work, "montage.mp4")
        _, plan = engine.render_montage(clips, song, an,
                                        {"quality": "draft", "beats_per_clip": 4, "layout": "fit"},
                                        out, lambda x: None, no_cancel)
        info = engine.probe(out)
        check("montage rendered at 1080x1920", (info["width"], info["height"]) == (1080, 1920),
              f"{info['width']}x{info['height']}")
        check("montage length matches the beat plan", abs(info["duration"] - plan["total"]) < 0.15,
              f"{info['duration']:.2f}s vs {plan['total']:.2f}s")

        out2 = os.path.join(work, "single.mp4")
        engine.render_single(clips[1], song, an, {"quality": "draft", "layout": "zoom"}, out2,
                             lambda x: None, no_cancel)
        info2 = engine.probe(out2)
        check("single Short rendered", (info2["width"], info2["height"]) == (1080, 1920) and info2["has_audio"],
              f"{info2['width']}x{info2['height']}, {info2['duration']:.2f}s")

        wide = next(c for c in clips if not c["info"]["vertical"])
        out3 = os.path.join(work, "enhanced.mp4")
        engine.render_enhanced(wide, {"quality": "draft", "layout": "fit"}, out3, lambda x: None, no_cancel)
        info3 = engine.probe(out3)
        check("enhanced clip rendered",
              (info3["width"], info3["height"]) == (1080, 1920) and info3["has_audio"]
              and abs(info3["duration"] - wide["info"]["duration"]) < 0.1,
              f"{info3['width']}x{info3['height']}, {info3['duration']:.2f}s")
    except Exception:  # noqa: BLE001
        ok = False
        lines.append("[FAIL] unexpected error:\n" + traceback.format_exc())
    finally:
        shutil.rmtree(work, ignore_errors=True)
    lines.append("RESULT: " + ("PASS" if ok else "FAIL"))
    text = "\n".join(lines) + "\n"
    if report_path:
        with open(report_path, "w", encoding="utf-8") as fh:
            fh.write(text)
    try:
        print(text)
    except Exception:  # noqa: BLE001
        pass
    return ok
