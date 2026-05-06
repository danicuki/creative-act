#!/usr/bin/env python3
"""End-to-end pipeline: audio file -> transcribed slideshow with Lyria music
and Nano Banana thumbnail -> uploaded to YouTube.

Each step is skipped if its output already exists. Re-runs are safe and free.
Use --force to rebuild a specific step or all of them.

Required setup:
  - GEMINI_API_KEY env var (Lyria + Nano Banana)
  - client_secret.json in this directory (YouTube OAuth)
"""

import argparse
import sys
from pathlib import Path

import make_music
import make_thumbnail
import make_video
import youtube_upload

DEFAULT_LANGUAGE = "pt"
DEFAULT_WHISPER_MODEL = "small"


def step_transcribe(audio: Path, model: str, language: str, force: bool):
    srt_path = audio.with_suffix(".srt")
    txt_path = audio.with_suffix(".txt")
    if srt_path.exists() and not force:
        print(f"[1/5] transcribe: skip (exists: {srt_path.name})")
        segments = make_video.read_srt(srt_path)
        duration = segments[-1][1] if segments else 0.0
        return txt_path, segments, duration
    print(f"[1/5] transcribe: {audio.name}")
    segments, duration = make_video.transcribe(audio, model, language)
    if not segments:
        sys.exit("no speech segments detected")
    make_video.write_transcripts(segments, audio)
    return txt_path, segments, duration


def step_music(audio: Path, force: bool) -> Path:
    music_dir = Path("music")
    music_dir.mkdir(exist_ok=True)
    out = music_dir / f"local_{audio.stem}.mp3"
    if out.exists() and not force:
        print(f"[2/5] music: skip (exists: {out.name})")
        return out
    print(f"[2/5] music: generating with Lyria 3 Pro")
    return make_music.make_music(input=audio, output=out)


def step_thumbnail(audio: Path, force: bool) -> Path:
    out = audio.with_name(f"{audio.stem}.thumbnail.jpg")
    if out.exists() and not force:
        print(f"[3/5] thumbnail: skip (exists: {out.name})")
        return out
    print(f"[3/5] thumbnail: generating with Nano Banana Pro")
    return make_thumbnail.make_thumbnail(input=audio, output=out)


def step_video(audio: Path, music: Path, model: str, language: str, force: bool,
               segments=None, duration: float = None) -> Path:
    out = audio.with_suffix(".mp4")
    if out.exists() and not force:
        print(f"[4/5] video: skip (exists: {out.name})")
        return out
    print(f"[4/5] video: rendering slideshow")
    return make_video.make_video(
        audio=audio,
        output=out,
        model=model,
        language=language,
        with_music=music,
        segments=segments,
        duration=duration,
    )


def step_upload(audio: Path, mp4: Path, thumbnail: Path, force: bool) -> dict:
    sidecar = audio.with_name(f"{audio.stem}.published.json")
    if sidecar.exists() and not force:
        print(f"[5/5] upload: skip (already published; see {sidecar.name})")
        import json
        return json.loads(sidecar.read_text())
    print(f"[5/5] upload: pushing to YouTube")
    return youtube_upload.publish(
        mp4=mp4,
        thumbnail=thumbnail,
        sidecar=sidecar,
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio", type=Path, help="input audio file (.flac etc.)")
    ap.add_argument("--model", default=DEFAULT_WHISPER_MODEL,
                    help=f"whisper model (default: {DEFAULT_WHISPER_MODEL})")
    ap.add_argument("--language", default=DEFAULT_LANGUAGE,
                    help=f"language code (default: {DEFAULT_LANGUAGE})")
    ap.add_argument("--dry-run", action="store_true",
                    help="run steps 1-4 but skip the YouTube upload")
    ap.add_argument("--force", choices=["all", "transcribe", "music", "thumbnail", "video", "upload"],
                    action="append", default=[],
                    help="force re-run of a step (repeatable)")
    args = ap.parse_args()

    if not args.audio.exists():
        sys.exit(f"audio not found: {args.audio}")

    force = set(args.force)
    f_all = "all" in force

    _txt, segments, duration = step_transcribe(args.audio, args.model, args.language, f_all or "transcribe" in force)
    music = step_music(args.audio, f_all or "music" in force)
    thumbnail = step_thumbnail(args.audio, f_all or "thumbnail" in force)
    mp4 = step_video(args.audio, music, args.model, args.language, f_all or "video" in force,
                     segments=segments, duration=duration)

    if args.dry_run:
        print("dry-run: stopping before upload")
        return
    step_upload(args.audio, mp4, thumbnail, f_all or "upload" in force)


if __name__ == "__main__":
    main()
