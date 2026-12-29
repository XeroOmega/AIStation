"""The "take" job (M12): cleans a voice recording and checks it against the ACX audiobook specs.

Run by jobs.py in the job folder: take.py --ffmpeg EXE [--deep-filter EXE] INPUT. Writes out/take-clean.wav
(48 kHz mono 24-bit), out/report.json and out/report.txt. The raw take is never changed.
Chain: mono -> high-pass 80 Hz -> cleanup (DeepFilterNet if installed, run on the CPU; else / if it fails, ffmpeg's
afftdn told the measured room tone) -> one fixed gain to -20 dB RMS (measured on the same
cleaned signal; ACX's RMS counts the pauses, which LUFS loudness skips) -> limiter, peaks <= -3.5 dB. Checks: RMS -23..-18 dB, peak <= -3 dB, noise floor <= -60 dB
(the quietest 0.5 s window = room tone between phrases).
"""
import argparse
import difflib
import json
import os
import shutil
import pathlib
import re
import subprocess
import sys

ACX = {"rms": (-23.0, -18.0), "peak": -3.0, "noise": -60.0}
BASE = "aformat=channel_layouts=mono,highpass=f=80,aresample=48000"
AFFTDN = "afftdn=nr=18:nf={nf:.0f}"           # nf: the measured room tone (the default -50 does ~nothing)
TARGET_RMS = -20.0
LIMIT = 10 ** (-3.5 / 20)                    # peaks at most -3.5 dB (ACX: -3 dB)
STATS = "astats=measure_perchannel=none:measure_overall=Peak_level+RMS_level"
BLOCKS = ("aformat=channel_layouts=mono,aresample=48000,asetnsamples=n=24000:p=0,astats=metadata=1:reset=1:"
          "measure_perchannel=RMS_level:measure_overall=none,ametadata=mode=print:key=lavfi.astats.1.RMS_level:file=-")


def ffmpeg(exe, args):
    r = subprocess.run([exe, "-hide_banner", "-nostats", "-nostdin", *args], capture_output=True, text=True)
    if r.returncode != 0:
        tail = " | ".join(r.stderr.strip().splitlines()[-3:])
        sys.exit(f"ffmpeg failed: {tail}")
    return r.stderr


def stats(exe, path, chain=None):
    """{peak, rms, noise} in dB. noise = the quietest 0.5 s block (room tone between phrases); astats' own
    "RMS trough" misreports it (it read -61 dB for gaps that are -85 dB)."""
    head = f"{chain}," if chain else ""
    err = ffmpeg(exe, ["-i", str(path), "-af", head + STATS, "-f", "null", "-"])
    got = {}
    for key, label in (("peak", "Peak level dB"), ("rms", "RMS level dB")):
        m = re.findall(rf"{label}: (-?[\d.]+|-inf)", err)
        got[key] = float(m[-1]) if m and m[-1] != "-inf" else -120.0     # digital silence counts as very quiet
    blocks = subprocess.run([exe, "-hide_banner", "-nostats", "-nostdin", "-loglevel", "error", "-i", str(path),
                             "-af", head + BLOCKS, "-f", "null", "-"], capture_output=True, text=True).stdout
    vals = [float(v) if v != "-inf" else -120.0 for v in re.findall(r"RMS_level=(-?[\d.]+|-inf)", blocks)]
    got["noise"] = min(vals) if vals else got["rms"]
    return got


def checks(s):
    lo, hi = ACX["rms"]
    return {"rms": {"value": s["rms"], "want": f"{lo} to {hi} dB", "ok": lo <= s["rms"] <= hi},
            "peak": {"value": s["peak"], "want": f"<= {ACX['peak']} dB", "ok": s["peak"] <= ACX["peak"]},
            "noise_floor": {"value": s["noise"], "want": f"<= {ACX['noise']} dB", "ok": s["noise"] <= ACX["noise"]}}


def deep_filter(exe, src, work):
    """DeepFilterNet on the CPU (the light slot never takes the GPU from Ollama). Returns the cleaned file."""
    d = work / "df"
    d.mkdir()
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="")
    r = subprocess.run([exe, "-o", str(d), str(src)], capture_output=True, text=True, env=env, timeout=6 * 3600)
    got = sorted(d.glob("*.wav"))
    if r.returncode != 0 or len(got) != 1:
        tail = " | ".join((r.stderr or r.stdout).strip().splitlines()[-2:])[-200:]
        raise RuntimeError(f"exit {r.returncode}, {len(got)} files" + (f": {tail}" if tail else ""))
    return got[0]


def _words(path):
    """[(word, start seconds)] from whisper.cpp's JSON (-oj; one word per entry with -ml 1 -sow). Also reads the
    segments / words layout of other whisper builds."""
    data = json.loads(pathlib.Path(path).read_text(errors="replace"))
    out = []
    for e in data.get("transcription") or []:
        for w in e.get("text", "").split():
            out.append((w, (e.get("offsets") or {}).get("from", 0) / 1000))
    for seg in data.get("segments") or []:
        for w in seg.get("words") or [{"text": seg.get("text", ""), "start": seg.get("start", 0)}]:
            out += [(t, float(w.get("start", 0))) for t in w.get("text", "").split()]
    return out


def norm(word):
    return re.sub(r"[^\w']+", "", word.lower()).strip("'")


def compare(script, said):
    """script: the text to read; said: [(word, seconds)]. -> {accuracy, missed, added, changed} (each item has a
    time: where it was said, or for a missed word, where the next said word starts)."""
    want = [w for w in (norm(x) for x in script.split()) if w]
    got = [(w, t) for w, t in ((norm(x), t) for x, t in said) if w]
    sm = difflib.SequenceMatcher(None, want, [w for w, _ in got], autojunk=False)
    at = lambda j: got[min(j, len(got) - 1)][1] if got else 0.0
    missed, added, changed = [], [], []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("replace", "delete"):
            pairs = list(zip(range(i1, i2), range(j1, j2))) if tag == "replace" else []
            for i, j in pairs:
                changed.append({"script": want[i], "said": got[j][0], "time": got[j][1]})
            for i in range(i1 + len(pairs), i2):
                missed.append({"word": want[i], "time": at(j1)})
            for j in range(j1 + len(pairs), j2):
                added.append({"word": got[j][0], "time": got[j][1]})
        elif tag == "insert":
            added += [{"word": got[j][0], "time": got[j][1]} for j in range(j1, j2)]
    ok = sum(b.size for b in sm.get_matching_blocks())
    return {"accuracy": round(100 * ok / len(want), 1) if want else 100.0, "words_script": len(want),
            "words_said": len(got), "missed": missed, "added": added, "changed": changed}


def mmss(t):
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def script_lines(c):
    lines = [f"Script check: {c['accuracy']}% of the script's words read as written "
             f"({c['words_said']} words heard, {c['words_script']} in the script)"]
    for key, title, fmt in (("missed", "Missed", lambda x: f"'{x['word']}'"),
                            ("added", "Added", lambda x: f"'{x['word']}'"),
                            ("changed", "Changed", lambda x: f"'{x['script']}' -> '{x['said']}'")):
        for x in c[key][:10]:
            lines.append(f"  {title}: {fmt(x)} at {mmss(x['time'])}")
        if len(c[key]) > 10:
            lines.append(f"  ... and {len(c[key]) - 10} more {title.lower()}")
    lines.append("  (The words come from speech recognition, which also makes mistakes: listen before re-recording.)")
    return lines


def transcribe(ffmpeg_exe, whisper, model, clean, work):
    w16 = work / "take-16k.wav"
    ffmpeg(ffmpeg_exe, ["-i", str(clean), "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-y", str(w16)])
    r = subprocess.run([whisper, "-m", model, "-l", "en", "-ml", "1", "-sow", "-oj", "-of", str(work / "words"),
                        "-np", str(w16)], capture_output=True, text=True, timeout=6 * 3600,
                       env=dict(os.environ, CUDA_VISIBLE_DEVICES=""))
    if r.returncode != 0 or not (work / "words.json").is_file():
        tail = " | ".join((r.stderr or r.stdout).strip().splitlines()[-2:])[-200:]
        raise RuntimeError(f"whisper exit {r.returncode}" + (f": {tail}" if tail else ""))
    return _words(work / "words.json")


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ffmpeg", required=True)
    a.add_argument("--deep-filter")
    a.add_argument("--whisper")
    a.add_argument("--whisper-model")
    a.add_argument("--script-file", help="the text the actor read (UTF-8)")
    a.add_argument("input")
    a = a.parse_args()
    exe, src = a.ffmpeg, pathlib.Path(a.input)
    out, work = pathlib.Path("out"), pathlib.Path("work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    raw = stats(exe, src)
    print("progress 10", flush=True)
    base = work / "base.wav"                              # mono, high-passed, 48 kHz: what cleanup starts from
    ffmpeg(exe, ["-i", str(src), "-af", BASE, "-c:a", "pcm_s16le" if a.deep_filter else "pcm_s24le", "-y", str(base)])
    cleanup, note, denoised = "", "", None
    if a.deep_filter:
        try:
            denoised = deep_filter(a.deep_filter, base, work)
            cleanup = "DeepFilterNet"
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            note = f"DeepFilterNet failed ({e}); used ffmpeg's cleanup instead"
    print("progress 40", flush=True)
    if denoised is None:
        denoised = work / "denoised.wav"
        ffmpeg(exe, ["-i", str(base), "-af", AFFTDN.format(nf=max(-80.0, min(-20.0, raw["noise"]))),
                     "-c:a", "pcm_s24le", "-y", str(denoised)])
        cleanup = cleanup or "ffmpeg afftdn"
    pre = stats(exe, denoised)                            # level after cleanup, before gain
    gain = max(-30.0, min(40.0, TARGET_RMS - pre["rms"]))
    print("progress 60", flush=True)
    chain = f"aformat=channel_layouts=mono,volume={gain:.2f}dB,aresample=48000,alimiter=limit={LIMIT:.4f}:level=0:attack=5:release=50"
    clean = out / "take-clean.wav"
    ffmpeg(exe, ["-i", str(denoised), "-af", chain, "-c:a", "pcm_s24le", "-y", str(clean)])
    print("progress 75", flush=True)
    check, check_note = None, ""
    if a.script_file:
        script = pathlib.Path(a.script_file).read_text(errors="replace")
        if not (a.whisper and a.whisper_model):
            check_note = ("no script check: whisper.cpp (whisper-cli + a ggml model) isn't set up on this machine"
                          if not a.whisper else "no script check: no whisper model (setting whisper_model)")
        else:
            try:
                check = compare(script, transcribe(exe, a.whisper, a.whisper_model, clean, work))
            except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as e:
                check_note = f"no script check: {e}"
    shutil.rmtree(work, ignore_errors=True)
    print("progress 90", flush=True)
    s = stats(exe, clean)
    acx = checks(s)
    report = {"raw": raw, "clean": s, "acx": acx, "acx_ok": all(c["ok"] for c in acx.values()),
              "gain_db": round(gain, 2), "cleanup": cleanup, "cleanup_note": note,
              "script_check": check, "script_note": check_note,
              "file": {"name": clean.name, "rate": 48000, "bits": 24, "channels": 1}}
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    lines = [f"Take: {src.name}", "ACX check of the cleaned take: " + ("PASS" if report["acx_ok"] else "NOT YET"), ""]
    names = {"rms": "Loudness (RMS)", "peak": "Peaks", "noise_floor": "Noise floor (room tone)"}
    for k, c in acx.items():
        lines.append(f"  {'ok ' if c['ok'] else 'FIX'} {names[k]}: {c['value']:.1f} dB (wanted {c['want']})")
    lines += ["", f"Cleanup: {cleanup}" + (f" ({note})" if note else ""),
              f"Raw take: RMS {raw['rms']:.1f} dB, peaks {raw['peak']:.1f} dB, room tone {raw['noise']:.1f} dB"]
    if not acx["noise_floor"]["ok"]:
        lines.append("Tip: the room is too loud for ACX even after cleanup. Record 5 s of silence first, turn off "
                     "fans / fridge, and get closer to the mic (then the gain can go down).")
    if raw["peak"] > -1.0:
        lines.append("Note: the raw take nearly clips (peaks above -1 dB). Turn the mic gain down a little; "
                     "a clipped take can't be repaired.")
    if check:
        lines += [""] + script_lines(check)
    elif check_note:
        lines += ["", check_note[0].upper() + check_note[1:]]
    (out / "report.txt").write_text("\n".join(lines) + "\n")
    print("progress 100", flush=True)


if __name__ == "__main__":
    main()
