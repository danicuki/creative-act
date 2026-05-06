#!/usr/bin/env python3
"""Generate a slideshow video from an audio file by transcribing it and
rendering each transcribed segment as a text slide."""

import argparse
import random
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont
from faster_whisper import WhisperModel

WIDTH, HEIGHT = 1920, 1080
BG = (18, 18, 22)
FG = (235, 230, 215)
FONT_PATH = "/System/Library/Fonts/Palatino.ttc"
MAX_FONT = 84
MIN_FONT = 44
SIDE_MARGIN = 180


def measure_lufs(path: Path) -> float:
    """Return EBU R128 integrated loudness in LUFS (negative number)."""
    result = subprocess.run(
        ["ffmpeg", "-nostats", "-hide_banner", "-i", str(path),
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    matches = re.findall(r"I:\s+(-?\d+(?:\.\d+)?)\s+LUFS", result.stderr)
    if not matches:
        raise RuntimeError(f"could not measure loudness of {path}")
    return float(matches[-1])


def transcribe(audio_path: Path, model_size: str, language: Optional[str]):
    print(f"loading whisper model: {model_size}", flush=True)
    model = WhisperModel(model_size, device="cpu", compute_type="int8")
    print(f"transcribing {audio_path.name}...", flush=True)
    segments, info = model.transcribe(
        str(audio_path),
        language=language,
        vad_filter=True,
        beam_size=5,
    )
    print(f"detected language: {info.language} (p={info.language_probability:.2f})", flush=True)
    out = []
    for seg in segments:
        text = seg.text.strip()
        if text:
            out.append((seg.start, seg.end, text))
            print(f"  [{seg.start:6.2f} -> {seg.end:6.2f}] {text}", flush=True)
    return out, info.duration


def fit_text(draw, text, max_w, max_h):
    for size in range(MAX_FONT, MIN_FONT - 1, -4):
        font = ImageFont.truetype(FONT_PATH, size)
        avg_char = font.getlength("abcdefghijklmnopqrstuvwxyz ") / 27
        cols = max(10, int(max_w / avg_char))
        wrapped = textwrap.fill(text, width=cols)
        bbox = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=size * 0.35, align="center")
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if w <= max_w and h <= max_h:
            return font, wrapped, size
    font = ImageFont.truetype(FONT_PATH, MIN_FONT)
    return font, textwrap.fill(text, width=cols), MIN_FONT


def render_slide(text: str, out_path: Path):
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    max_w = WIDTH - 2 * SIDE_MARGIN
    max_h = HEIGHT - 2 * 140
    font, wrapped, size = fit_text(draw, text, max_w, max_h)
    bbox = draw.multiline_textbbox((0, 0), wrapped, font=font, spacing=size * 0.35, align="center")
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (WIDTH - w) / 2 - bbox[0]
    y = (HEIGHT - h) / 2 - bbox[1]
    draw.multiline_text((x, y), wrapped, fill=FG, font=font, spacing=size * 0.35, align="center")
    img.save(out_path, "PNG")


def read_srt(srt_path: Path):
    """Parse a .srt file back into [(start, end, text), ...] segments."""
    import re as _re
    text = srt_path.read_text(encoding="utf-8")
    blocks = _re.split(r"\n\n+", text.strip())
    out = []
    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 3:
            continue
        def _ts(s):
            h, m, rest = s.split(":")
            sec, ms = rest.replace(",", ".").split(".")
            return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000
        times = lines[1].split(" --> ")
        start, end = _ts(times[0].strip()), _ts(times[1].strip())
        body = " ".join(lines[2:]).strip()
        if body:
            out.append((start, end, body))
    return out


def write_transcripts(segments, audio_path: Path):
    txt_path = audio_path.with_suffix(".txt")
    srt_path = audio_path.with_suffix(".srt")
    txt_path.write_text(" ".join(text for _s, _e, text in segments) + "\n", encoding="utf-8")

    def fmt(t: float) -> str:
        h = int(t // 3600)
        m = int((t % 3600) // 60)
        s = int(t % 60)
        ms = int(round((t - int(t)) * 1000))
        if ms == 1000:
            s += 1
            ms = 0
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    with srt_path.open("w", encoding="utf-8") as f:
        for i, (start, end, text) in enumerate(segments, 1):
            f.write(f"{i}\n{fmt(start)} --> {fmt(end)}\n{text}\n\n")
    print(f"transcript: {txt_path.name}, {srt_path.name}", flush=True)


def build_concat_list(segments, total_duration, slides_dir: Path):
    lines = []
    for i, (start, end, _text) in enumerate(segments):
        next_start = segments[i + 1][0] if i + 1 < len(segments) else max(end, total_duration)
        duration = max(0.5, next_start - start)
        slide = slides_dir / f"slide_{i:04d}.png"
        lines.append(f"file '{slide.as_posix()}'")
        lines.append(f"duration {duration:.3f}")
    last_slide = slides_dir / f"slide_{len(segments) - 1:04d}.png"
    lines.append(f"file '{last_slide.as_posix()}'")
    return "\n".join(lines) + "\n"


def make_video(
    audio: Path,
    output: Optional[Path] = None,
    model: str = "medium",
    language: Optional[str] = None,
    with_music: Optional[Path] = None,
    music_offset_db: float = 15.0,
    voice_target_lufs: float = -16.0,
    no_voice_normalize: bool = False,
    keep_temp: bool = False,
    segments=None,
    duration: Optional[float] = None,
) -> Path:
    if not audio.exists():
        sys.exit(f"audio not found: {audio}")
    out_path = output or audio.with_suffix(".mp4")

    if segments is None:
        segments, duration = transcribe(audio, model, language)
        if not segments:
            sys.exit("no speech segments detected")
        write_transcripts(segments, audio)
    elif duration is None:
        duration = segments[-1][1]  # fall back to last segment end time

    work_dir = Path(tempfile.mkdtemp(prefix="slides_"))
    print(f"rendering {len(segments)} slides into {work_dir}", flush=True)
    for i, (_s, _e, text) in enumerate(segments):
        render_slide(text, work_dir / f"slide_{i:04d}.png")

    concat_list = work_dir / "concat.txt"
    concat_list.write_text(build_concat_list(segments, duration, work_dir))

    print(f"encoding {out_path}", flush=True)
    cmd = [
        "ffmpeg", "-y",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-i", str(audio),
    ]
    music_path = with_music
    if music_path and music_path.is_dir():
        candidates = sorted(
            p for p in music_path.iterdir()
            if p.suffix.lower() in {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac"}
        )
        if not candidates:
            sys.exit(f"no audio files in music directory: {music_path}")
        music_path = random.choice(candidates)
        print(f"random music pick: {music_path.name}", flush=True)

    normalize_voice = not no_voice_normalize
    voice_chain = (f"loudnorm=I={voice_target_lufs:.1f}:TP=-1.5:LRA=11"
                   if normalize_voice else "anull")
    effective_voice_lufs = voice_target_lufs if normalize_voice else None

    if music_path:
        if not music_path.exists():
            sys.exit(f"music file not found: {music_path}")
        print("measuring loudness...", flush=True)
        if effective_voice_lufs is None:
            effective_voice_lufs = measure_lufs(audio)
            print(f"  voice: {effective_voice_lufs:.1f} LUFS (no normalization)", flush=True)
        else:
            print(f"  voice: normalizing to {effective_voice_lufs:.1f} LUFS", flush=True)
        music_lufs = measure_lufs(music_path)
        gain_db = effective_voice_lufs - music_offset_db - music_lufs
        gain_db = min(gain_db, 6.0)
        print(f"  music: {music_lufs:.1f} LUFS -> applying {gain_db:+.1f} dB "
              f"(target {effective_voice_lufs - music_offset_db:.1f} LUFS)", flush=True)
        fade = 2.0
        fade_out_start = max(0.0, duration - fade)
        cmd += ["-stream_loop", "-1", "-i", str(music_path)]
        filt = (
            f"[1:a]{voice_chain}[v];"
            f"[2:a]volume={gain_db:.2f}dB,"
            f"afade=t=in:st=0:d={fade},"
            f"afade=t=out:st={fade_out_start:.3f}:d={fade}[bg];"
            f"[v][bg]amix=inputs=2:duration=first:normalize=0[a]"
        )
        cmd += [
            "-filter_complex", filt,
            "-map", "0:v", "-map", "[a]",
        ]
    elif normalize_voice:
        print(f"normalizing voice to {voice_target_lufs:.1f} LUFS", flush=True)
        cmd += ["-af", voice_chain]
    cmd += [
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)

    if keep_temp:
        print(f"intermediate files kept at {work_dir}")
    else:
        shutil.rmtree(work_dir)
    print(f"done: {out_path}")
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", type=Path, help="input audio file")
    ap.add_argument("-o", "--output", type=Path, help="output mp4 (default: <audio stem>.mp4)")
    ap.add_argument("--model", default="medium", help="whisper model: tiny|base|small|medium|large-v3")
    ap.add_argument("--language", default=None, help="language code (e.g. pt). None = auto-detect")
    ap.add_argument("--with-music", type=Path, default=None, help="background music: a file, or a directory to pick from at random")
    ap.add_argument("--music-offset-db", type=float, default=15.0, help="how many dB below the voice the music should sit (default 15)")
    ap.add_argument("--voice-target-lufs", type=float, default=-16.0, help="normalize voice to this LUFS (default -16)")
    ap.add_argument("--no-voice-normalize", action="store_true", help="skip voice loudness normalization")
    ap.add_argument("--keep-temp", action="store_true", help="keep intermediate slides + concat list")
    args = ap.parse_args()
    make_video(
        audio=args.audio,
        output=args.output,
        model=args.model,
        language=args.language,
        with_music=args.with_music,
        music_offset_db=args.music_offset_db,
        voice_target_lufs=args.voice_target_lufs,
        no_voice_normalize=args.no_voice_normalize,
        keep_temp=args.keep_temp,
    )


if __name__ == "__main__":
    main()
