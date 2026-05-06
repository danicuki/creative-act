#!/usr/bin/env python3
"""Generate a YouTube thumbnail for an audio/transcript pair using
Google's Gemini 3 Pro Image model (Nano Banana Pro).

Reads the .txt transcript next to the audio (or the .txt directly), uses
the filename stem as the headline, sends a styled prompt to the model,
and writes a 1280x720 JPG ready for YouTube upload.

Requires GEMINI_API_KEY in the environment. Get one at aistudio.google.com.
"""

import argparse
import base64
import io
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image

MODEL = "gemini-3-pro-image-preview"
ENDPOINT = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"

DEFAULT_STYLE = (
    "minimalist contemplative cinematic composition, soft warm golden-hour lighting, "
    "ethereal atmosphere, painterly textures, muted earthy palette with cream and "
    "deep indigo accents, subtle abstract visual motif suggesting introspection and "
    "stillness, shallow depth of field, no people, no logos, no watermarks"
)

YT_W, YT_H = 1280, 720


def build_prompt(headline: str, transcript: str, style: str, render_text: bool) -> str:
    excerpt = transcript.strip().replace("\n", " ")
    if len(excerpt) > 800:
        excerpt = excerpt[:800].rsplit(" ", 1)[0] + "..."

    text_clause = (
        f"Render the title \"{headline}\" prominently in the image as elegant "
        f"serif typography (Palatino-style), high contrast against the background, "
        f"placed for a balanced 16:9 YouTube thumbnail composition. "
        if render_text
        else "Do not render any text or typography in the image. "
    )

    return (
        f"Create a YouTube thumbnail (16:9) for a contemplative spoken-word "
        f"piece in Portuguese titled \"{headline}\". The content explores: {excerpt}\n\n"
        f"{text_clause}"
        f"Visual style: {style}. "
        f"The image must read clearly at small sizes — strong focal point, high "
        f"contrast, no clutter. Cinematic, intentional, evocative — not stock-photo generic."
    )


def call_gemini(prompt: str, api_key: str) -> bytes:
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseModalities": ["TEXT", "IMAGE"],
            "imageConfig": {"aspectRatio": "16:9", "imageSize": "2K"},
        },
    }
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            payload = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Gemini API error {e.code}: {e.read().decode('utf-8', errors='replace')}")

    candidates = payload.get("candidates", [])
    if not candidates:
        sys.exit(f"no candidates in response: {json.dumps(payload)[:500]}")
    for part in candidates[0]["content"]["parts"]:
        if "inlineData" in part and part["inlineData"].get("data"):
            return base64.b64decode(part["inlineData"]["data"])
    sys.exit(f"no image in response: {json.dumps(payload)[:500]}")


def resize_for_youtube(img_bytes: bytes, out_path: Path):
    img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    img = img.resize((YT_W, YT_H), Image.LANCZOS)
    quality = 92
    while True:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= 2_000_000 or quality <= 70:
            break
        quality -= 5
    out_path.write_bytes(buf.getvalue())
    return buf.tell(), quality


def make_thumbnail(
    input: Path,
    headline: str = None,
    style: str = DEFAULT_STYLE,
    no_text_overlay: bool = False,
    output: Path = None,
) -> Path:
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        sys.exit("set GEMINI_API_KEY (get one at https://aistudio.google.com/apikey)")

    txt_path = input if input.suffix.lower() == ".txt" else input.with_suffix(".txt")
    if not txt_path.exists():
        sys.exit(f"transcript not found: {txt_path}\nrun make_video.py first to generate it")

    transcript = txt_path.read_text(encoding="utf-8")
    final_headline = headline or input.stem
    out_path = output or input.with_name(f"{input.stem}.thumbnail.jpg")

    prompt = build_prompt(final_headline, transcript, style, not no_text_overlay)
    print(f"headline: {final_headline}")
    print(f"prompt:\n  {prompt}\n")
    print(f"calling {MODEL}...")
    img_bytes = call_gemini(prompt, api_key)
    size, quality = resize_for_youtube(img_bytes, out_path)
    print(f"done: {out_path} ({size:,} bytes, JPEG q={quality}, {YT_W}x{YT_H})")
    return out_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", type=Path, help="audio file or its .txt transcript")
    ap.add_argument("--headline", default=None, help="title text (default: filename stem)")
    ap.add_argument("--style", default=DEFAULT_STYLE, help="visual style description")
    ap.add_argument("--no-text-overlay", action="store_true",
                    help="don't ask the model to render the title in the image")
    ap.add_argument("-o", "--output", type=Path, default=None,
                    help="output JPG path (default: <stem>.thumbnail.jpg)")
    args = ap.parse_args()
    make_thumbnail(
        input=args.input,
        headline=args.headline,
        style=args.style,
        no_text_overlay=args.no_text_overlay,
        output=args.output,
    )


if __name__ == "__main__":
    main()
