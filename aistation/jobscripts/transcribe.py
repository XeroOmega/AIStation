"""The "transcribe" job (M12): speech to text with whisper.cpp's whisper-cli, on the CPU.

Run by jobs.py in the job folder: transcribe.py --ffmpeg EXE --whisper EXE --model GGML --lang L INPUT.
Any audio / video ffmpeg reads -> 16 kHz mono WAV (what whisper-cli takes) -> out/transcript.txt, .srt, .vtt.
The input is never changed.
"""
import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys

PROGRESS = re.compile(r"progress\s*=\s*(\d+)\s*%")       # whisper-cli -pp (checked against its source: see jobs.py)
FORMATS = ("txt", "srt", "vtt")


def threads(cpus=None):
    """All cores but two (the machine stays usable; the CPU slot is this job's alone). cpus: the machine's limit
    (fewer while standing in for a smaller one)."""
    return max(1, (cpus or os.cpu_count() or 2) - 2)


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--ffmpeg", required=True)
    a.add_argument("--whisper", required=True)
    a.add_argument("--model", required=True)
    a.add_argument("--lang", default="en")
    a.add_argument("--cpus", type=int)
    a.add_argument("input")
    a = a.parse_args()
    model = pathlib.Path(a.model)
    if a.lang != "en" and ".en" in model.name:
        sys.exit(f"the whisper model here ({model.name}) only knows English; language {a.lang!r} needs a "
                 f"multilingual one (e.g. ggml-small.bin, setting whisper_model)")
    out, work = pathlib.Path("out"), pathlib.Path("work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    w16 = work / "audio-16k.wav"
    r = subprocess.run([a.ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-i", a.input, "-vn", "-ar", "16000",
                        "-ac", "1", "-c:a", "pcm_s16le", "-y", str(w16)], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("ffmpeg couldn't read the audio: " + " | ".join(r.stderr.strip().splitlines()[-2:])[-300:])
    print("progress 5", flush=True)
    cmd = [a.whisper, "-m", str(model), "-l", a.lang, "-t", str(threads(a.cpus)), "-pp",
           "-otxt", "-osrt", "-ovtt", "-of", str(out / "transcript"), str(w16)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env=dict(os.environ, CUDA_VISIBLE_DEVICES=""))
    tail, last = [], 5
    for line in p.stdout:
        line = line.rstrip()
        m = PROGRESS.search(line)
        if m:
            pct = 5 + int(int(m.group(1)) * 0.9)               # 5..95: the conversion before, the files after
            if pct > last:
                last = pct
                print(f"progress {pct}", flush=True)
        elif line:
            tail = (tail + [line])[-3:]
    rc = p.wait()
    missing = [f for f in FORMATS if not (out / f"transcript.{f}").is_file()]
    if rc != 0 or missing:
        sys.exit(f"whisper exit {rc}" + (f", no {', '.join(missing)} file" if missing else "") +
                 (": " + " | ".join(tail)[-300:] if tail else ""))
    words = len((out / "transcript.txt").read_text(errors="replace").split())
    shutil.rmtree(work, ignore_errors=True)
    print(f"transcribed: {words} words", flush=True)
    print("progress 100", flush=True)


if __name__ == "__main__":
    main()
