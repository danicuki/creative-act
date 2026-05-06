#!/usr/bin/env python3
"""Download Suno songs listed in music_urls.txt into ./music/.

Idempotent: files already present are skipped. Each track is saved as
./music/<uuid>.mp3 using the UUID from the Suno URL.
"""

import argparse
import re
import shutil
import sys
import urllib.request
from pathlib import Path

SUNO_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SUNO_AUDIOPIPE = "https://audiopipe.suno.ai/?item_id={uuid}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--urls-file", type=Path, default=Path("music_urls.txt"),
                    help="text file with one Suno URL per line (default: music_urls.txt)")
    ap.add_argument("--music-dir", type=Path, default=Path("music"),
                    help="output directory (default: music)")
    args = ap.parse_args()

    if not args.urls_file.exists():
        sys.exit(f"URL list not found: {args.urls_file}\n"
                 f"create it with one Suno URL per line, e.g.\n"
                 f"  https://suno.com/song/15a6fb2a-c642-436b-8122-0336295b4a8d")

    args.music_dir.mkdir(exist_ok=True)
    lines = [ln.strip() for ln in args.urls_file.read_text().splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]

    downloaded = skipped = failed = 0
    for line in lines:
        m = SUNO_UUID_RE.search(line)
        if not m:
            print(f"  skip (no UUID): {line}")
            continue
        uuid = m.group(0)
        dest = args.music_dir / f"{uuid}.mp3"
        if dest.exists() and dest.stat().st_size > 0:
            skipped += 1
            continue
        url = SUNO_AUDIOPIPE.format(uuid=uuid)
        print(f"  downloading {uuid}...")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp, dest.open("wb") as f:
                shutil.copyfileobj(resp, f)
            downloaded += 1
        except Exception as e:
            print(f"    failed: {e}")
            failed += 1
            if dest.exists():
                dest.unlink()

    print(f"done: {downloaded} downloaded, {skipped} already present, {failed} failed")


if __name__ == "__main__":
    main()
