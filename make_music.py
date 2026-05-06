#!/usr/bin/env python3
"""Generate ambient instrumental background music with Google's Lyria 3 Pro.

Reads the .txt transcript next to the audio (or the .txt directly), uses
its content as mood context, and writes an MP3 to ./music/ so make_video.py
can pick it up via --with-music music.

Requires GEMINI_API_KEY in the environment. Get one at aistudio.google.com.
Lyria 3 Pro is a paid-tier preview model.
"""

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

PRO_MODEL = "lyria-3-pro-preview"
CLIP_MODEL = "lyria-3-clip-preview"

DEFAULT_STYLE = (
    "ambient instrumental, contemplative, soft warm pads, slow tempo, "
    "gentle harmonic motion, no vocals, no drums"
)

STYLE_VARIATIONS = [
    DEFAULT_STYLE,
    "atmospheric drone with warm synth textures, slowly evolving harmony, "
    "meditative mood, no percussion, no singing",
    "minimal cinematic ambient soundscape, sustained tones, gentle harmonic shifts, "
    "hushed and introspective, instrumental only",
    "spacious floating chords with soft string layers, slow temporal flow, "
    "peaceful and reflective, no beats, no voice",
    "calm tonal bed of layered pads and subtle bowed strings, glacial pace, "
    "contemplative atmosphere, instrumental",
    "gentle modal harmony on warm electric piano and pads, unhurried, "
    "quiet and reverent, no drums, no vocals",
]


class FilteredError(Exception):
    """Raised when Lyria's safety/copyright filter rejects the generation."""


def build_prompt(style: str, duration_s: int, theme_phrase: str = "",
                 mood_excerpt: str = "") -> str:
    base = f"Compose {duration_s} seconds of {style}."
    if theme_phrase:
        base += f" Thematic inspiration: {theme_phrase.strip()}."
    if mood_excerpt:
        excerpt = mood_excerpt.strip().replace("\n", " ")
        if len(excerpt) > 300:
            excerpt = excerpt[:300].rsplit(" ", 1)[0] + "..."
        base += f" Mood inspired by: {excerpt}"
    return base


def derive_theme(title: str, transcript: str, words: int) -> str:
    """Combine the title with the first N words of the transcript.
    Short enough to not trigger Lyria's copyright filter."""
    snippet = ""
    if transcript and words > 0:
        toks = [t for t in transcript.strip().split() if t]
        snippet = " ".join(toks[:words]).rstrip(",.;:—-").strip()
    if title and snippet:
        return f"{title} — {snippet}"
    return title or snippet


def call_lyria(prompt: str, api_key: str, model: str) -> bytes:
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
        },
    }
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            payload = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Lyria API error {e.code}: {e.read().decode('utf-8', errors='replace')}")

    candidates = payload.get("candidates", [])
    if not candidates:
        sys.exit(f"no candidates in response:\n{json.dumps(payload, indent=2)[:2000]}")
    cand = candidates[0]
    if "content" not in cand:
        finish = cand.get("finishReason", "")
        msg = cand.get("finishMessage", "")
        if finish in {"OTHER", "RECITATION", "SAFETY"} or "copyrighted" in msg.lower():
            raise FilteredError(msg or finish or "filtered")
        sys.exit(f"no content in candidate. full response:\n"
                 f"{json.dumps(payload, indent=2)[:3000]}")
    for part in cand["content"].get("parts", []):
        if "inlineData" in part and part["inlineData"].get("data"):
            return base64.b64decode(part["inlineData"]["data"])
    sys.exit(f"no audio in response:\n{json.dumps(payload, indent=2)[:2000]}")


def make_music(
    input: Path,
    duration: int = 180,
    style: str = DEFAULT_STYLE,
    prompt: str = None,
    with_transcript: bool = False,
    theme_words: int = 20,
    clip: bool = False,
    retries: int = 5,
    output: Path = None,
) -> Path:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        sys.exit("set GEMINI_API_KEY (get one at https://aistudio.google.com/apikey)")

    stem = input.stem
    txt_path = input if input.suffix.lower() == ".txt" else input.with_suffix(".txt")

    transcript_text = ""
    if prompt is None and (theme_words > 0 or with_transcript):
        if txt_path.exists():
            transcript_text = txt_path.read_text(encoding="utf-8")
        elif with_transcript:
            sys.exit(f"transcript not found: {txt_path}\nrun make_video.py first or drop --with-transcript")

    theme_phrase = derive_theme(stem, transcript_text, theme_words) if prompt is None else ""
    excerpt = transcript_text if (prompt is None and with_transcript) else ""

    if output:
        out_path = output
    else:
        music_dir = Path("music")
        music_dir.mkdir(exist_ok=True)
        out_path = music_dir / f"local_{stem}.mp3"

    model = CLIP_MODEL if clip else PRO_MODEL

    if prompt:
        attempts = [prompt]
    else:
        styles = [style] + [s for s in STYLE_VARIATIONS if s != style]
        attempts = [build_prompt(s, duration, theme_phrase, excerpt)
                    for s in styles[:max(1, retries)]]

    last_err = None
    for i, attempt in enumerate(attempts, 1):
        print(f"attempt {i}/{len(attempts)} -> {model}")
        print(f"  prompt: {attempt}")
        try:
            mp3_bytes = call_lyria(attempt, api_key, model)
            out_path.write_bytes(mp3_bytes)
            print(f"done: {out_path} ({len(mp3_bytes):,} bytes)")
            return out_path
        except FilteredError as e:
            last_err = e
            print(f"  filtered: {e} — retrying with a different style")
    sys.exit(f"Lyria filter rejected all {len(attempts)} attempts. last message: {last_err}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path, help="audio file or its .txt transcript")
    ap.add_argument("--duration", type=int, default=180, help="target duration in seconds (default 180; Lyria Pro caps ~180s)")
    ap.add_argument("--style", default=DEFAULT_STYLE, help="musical style description")
    ap.add_argument("--prompt", default=None, help="override the full prompt (ignores --style and --with-transcript)")
    ap.add_argument("--with-transcript", action="store_true",
                    help="include up-to-300-char transcript excerpt as mood context (off by default; can trigger Lyria's copyright filter)")
    ap.add_argument("--theme-words", type=int, default=20,
                    help="how many words from the start of the transcript to add as a thematic phrase (default 20; 0 to disable)")
    ap.add_argument("--clip", action="store_true", help="use lyria-3-clip-preview (30s clips, cheaper) instead of pro")
    ap.add_argument("--retries", type=int, default=5, help="how many style variations to try before giving up (default 5)")
    ap.add_argument("-o", "--output", type=Path, default=None, help="output mp3 path (default: music/local_<stem>.mp3)")
    args = ap.parse_args()
    make_music(
        input=args.input,
        duration=args.duration,
        style=args.style,
        prompt=args.prompt,
        with_transcript=args.with_transcript,
        theme_words=args.theme_words,
        clip=args.clip,
        retries=args.retries,
        output=args.output,
    )


if __name__ == "__main__":
    main()
