#!/usr/bin/env python3
"""Upload an MP4 to YouTube, set its thumbnail, and add it to a playlist.

OAuth setup (one-time):
  1. Go to https://console.cloud.google.com -> create project.
  2. Enable "YouTube Data API v3".
  3. OAuth consent screen: External, add yourself as test user.
  4. Credentials -> Create OAuth 2.0 Client ID -> Desktop app.
     Download as `client_secret.json` into this directory.

First run opens a browser for consent and caches credentials in
`.youtube_token.json`. Subsequent runs auto-refresh.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
]
CLIENT_SECRET = Path("client_secret.json")
TOKEN_FILE = Path(".youtube_token.json")
DEFAULT_PLAYLIST = "PLjGN96vX3BTJ4LmDWbYKPAuU7sSEJR_0k"
DEFAULT_CATEGORY = "22"  # People & Blogs


def get_credentials() -> Credentials:
    creds: Optional[Credentials] = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        TOKEN_FILE.write_text(creds.to_json())
        return creds
    if not CLIENT_SECRET.exists():
        sys.exit(
            f"missing {CLIENT_SECRET}. download OAuth client (Desktop app) from "
            f"https://console.cloud.google.com/apis/credentials and place it here."
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0)
    TOKEN_FILE.write_text(creds.to_json())
    return creds


def upload_video(youtube, mp4: Path, title: str, description: str,
                 privacy: str, language: str, category: str) -> str:
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "categoryId": category,
            "defaultLanguage": language,
            "defaultAudioLanguage": language,
        },
        "status": {
            "privacyStatus": privacy,
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(mp4), chunksize=-1, resumable=True, mimetype="video/mp4")
    print(f"uploading {mp4.name} ({mp4.stat().st_size:,} bytes)...", flush=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"  {int(status.progress() * 100)}%", flush=True)
    video_id = response["id"]
    print(f"  videoId: {video_id}")
    return video_id


def set_thumbnail(youtube, video_id: str, jpg: Path) -> None:
    print(f"setting thumbnail {jpg.name}...", flush=True)
    youtube.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(jpg))).execute()


def add_to_playlist(youtube, video_id: str, playlist_id: str) -> str:
    print(f"adding to playlist {playlist_id}...", flush=True)
    resp = youtube.playlistItems().insert(
        part="snippet",
        body={
            "snippet": {
                "playlistId": playlist_id,
                "resourceId": {"kind": "youtube#video", "videoId": video_id},
            }
        },
    ).execute()
    return resp["id"]


def publish(
    mp4: Path,
    title: Optional[str] = None,
    description: Optional[str] = None,
    description_file: Optional[Path] = None,
    footer_file: Optional[Path] = Path("footer.txt"),
    thumbnail: Optional[Path] = None,
    playlist: str = DEFAULT_PLAYLIST,
    privacy: str = "public",
    language: str = "pt",
    category: str = DEFAULT_CATEGORY,
    sidecar: Optional[Path] = None,
) -> dict:
    if not mp4.exists():
        sys.exit(f"video not found: {mp4}")
    title = title or mp4.stem

    if description is None:
        body_text = ""
        if description_file:
            if not description_file.exists():
                sys.exit(f"description file not found: {description_file}")
            body_text = description_file.read_text(encoding="utf-8").strip()
        else:
            default_txt = mp4.with_suffix(".txt")
            if default_txt.exists():
                body_text = default_txt.read_text(encoding="utf-8").strip()
        footer_text = ""
        if footer_file and footer_file.exists():
            footer_text = footer_file.read_text(encoding="utf-8").strip()
        description = (body_text + ("\n\n" + footer_text if footer_text else "")).strip()

    if thumbnail is None:
        guess = mp4.with_name(f"{mp4.stem}.thumbnail.jpg")
        thumbnail = guess if guess.exists() else None

    creds = get_credentials()
    youtube = build("youtube", "v3", credentials=creds)

    try:
        video_id = upload_video(youtube, mp4, title, description, privacy, language, category)
        if thumbnail:
            set_thumbnail(youtube, video_id, thumbnail)
        playlist_item_id = add_to_playlist(youtube, video_id, playlist) if playlist else None
    except HttpError as e:
        sys.exit(f"YouTube API error: {e}")

    result = {
        "videoId": video_id,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "playlistId": playlist,
        "playlistItemId": playlist_item_id,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    }
    if sidecar:
        sidecar.write_text(json.dumps(result, indent=2) + "\n")
    print(f"done: {result['url']}")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video", type=Path, help="MP4 to upload")
    ap.add_argument("--title", default=None, help="video title (default: filename stem)")
    ap.add_argument("--description-file", type=Path, default=None,
                    help="path to description text (default: <stem>.txt)")
    ap.add_argument("--footer-file", type=Path, default=Path("footer.txt"),
                    help="path to footer text appended to description (default: footer.txt)")
    ap.add_argument("--thumbnail", type=Path, default=None,
                    help="thumbnail JPG (default: <stem>.thumbnail.jpg if it exists)")
    ap.add_argument("--playlist", default=DEFAULT_PLAYLIST,
                    help=f"playlist ID (default: {DEFAULT_PLAYLIST})")
    ap.add_argument("--privacy", choices=["public", "unlisted", "private"], default="public")
    ap.add_argument("--language", default="pt")
    ap.add_argument("--category", default=DEFAULT_CATEGORY,
                    help=f"YouTube category ID (default: {DEFAULT_CATEGORY} = People & Blogs)")
    ap.add_argument("--sidecar", type=Path, default=None,
                    help="write JSON result to this file (default: <stem>.published.json)")
    args = ap.parse_args()

    sidecar = args.sidecar or args.video.with_name(f"{args.video.stem}.published.json")
    publish(
        mp4=args.video,
        title=args.title,
        description_file=args.description_file,
        footer_file=args.footer_file,
        thumbnail=args.thumbnail,
        playlist=args.playlist,
        privacy=args.privacy,
        language=args.language,
        category=args.category,
        sidecar=sidecar,
    )


if __name__ == "__main__":
    main()
