"""Google Drive API v3 helper using user OAuth2 refresh token."""

from __future__ import annotations

import io
import mimetypes
from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

from src.config import Settings

TRANSCRIPT_EXTENSIONS = (".json", ".vtt", ".srt", ".txt")


class GDriveClient:
    """Handles Drive listing, downloading, uploading, folder creation, and moving."""

    def __init__(self, settings: Settings) -> None:
        creds = Credentials(
            token=None,
            refresh_token=settings.gdrive_refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=settings.gdrive_client_id,
            client_secret=settings.gdrive_client_secret,
            scopes=["https://www.googleapis.com/auth/drive"],
        )
        creds.refresh(Request())
        self.service = build("drive", "v3", credentials=creds, cache_discovery=False)

    def get_file_metadata(self, file_id: str) -> dict:
        return (
            self.service.files()
            .get(fileId=file_id, fields="id, name, mimeType, size, parents")
            .execute()
        )

    def find_matching_transcript(self, folder_id: str, video_name: str) -> Optional[dict]:
        """Search folder_id for <video_stem>.(json|vtt|srt|txt), prioritizing richer formats."""
        stem = Path(video_name).stem.lower()
        query = f"'{folder_id}' in parents and trashed = false"
        resp = (
            self.service.files()
            .list(q=query, fields="files(id, name, mimeType, size)", pageSize=200)
            .execute()
        )
        candidates: dict[str, dict] = {}
        for item in resp.get("files", []):
            p = Path(item["name"])
            ext = p.suffix.lower()
            if ext in TRANSCRIPT_EXTENSIONS and p.stem.lower() == stem:
                candidates[ext] = item

        for ext in TRANSCRIPT_EXTENSIONS:
            if ext in candidates:
                return candidates[ext]
        return None

    def list_audio_files(self, raw_folder_id: str) -> list[dict]:
        """List audio tracks from raw_folder_id/Background_Music (if present) and raw_folder_id."""
        audio_exts = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")
        folder_ids = [raw_folder_id]
        q_sub = (
            f"'{raw_folder_id}' in parents and "
            f"mimeType = 'application/vnd.google-apps.folder' and "
            f"name = 'Background_Music' and trashed = false"
        )
        sub_resp = self.service.files().list(q=q_sub, fields="files(id)", pageSize=3).execute()
        sub_files = sub_resp.get("files", [])
        if sub_files:
            folder_ids.insert(0, sub_files[0]["id"])

        tracks: list[dict] = []
        seen: set[str] = set()
        for fid in folder_ids:
            q = f"'{fid}' in parents and trashed = false"
            resp = (
                self.service.files()
                .list(q=q, orderBy="modifiedTime desc", fields="files(id, name, mimeType)", pageSize=100)
                .execute()
            )
            for item in resp.get("files", []):
                if item["id"] in seen:
                    continue
                mime = (item.get("mimeType") or "").lower()
                if mime.startswith("audio/") or Path(item["name"]).suffix.lower() in audio_exts:
                    seen.add(item["id"])
                    tracks.append(item)
        return tracks

    def download_file(self, file_id: str, dest_path: Path) -> Path:
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        request = self.service.files().get_media(fileId=file_id)
        with io.FileIO(dest_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request, chunksize=16 * 1024 * 1024)
            done = False
            while not done:
                status, done = downloader.next_chunk()
                if status:
                    print(f"[gdrive] Download {dest_path.name}: {int(status.progress() * 100)}%")
        return dest_path

    def get_or_create_folder(self, parent_id: str, folder_name: str) -> dict:
        safe_name = folder_name.replace("'", "\\'")
        query = (
            f"'{parent_id}' in parents and "
            f"mimeType = 'application/vnd.google-apps.folder' and "
            f"name = '{safe_name}' and trashed = false"
        )
        resp = (
            self.service.files()
            .list(q=query, fields="files(id, name, webViewLink)", pageSize=5)
            .execute()
        )
        files = resp.get("files", [])
        if files:
            return files[0]

        metadata = {
            "name": folder_name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        }
        return (
            self.service.files()
            .create(body=metadata, fields="id, name, webViewLink")
            .execute()
        )

    def upload_file(self, local_path: Path, parent_id: str, mime_type: Optional[str] = None) -> dict:
        if mime_type is None:
            guessed, _ = mimetypes.guess_type(str(local_path))
            mime_type = guessed or "application/octet-stream"

        media = MediaFileUpload(str(local_path), mimetype=mime_type, resumable=True, chunksize=8 * 1024 * 1024)
        body = {"name": local_path.name, "parents": [parent_id]}
        request = self.service.files().create(
            body=body,
            media_body=media,
            fields="id, name, webViewLink",
        )
        response = None
        while response is None:
            status, response = request.next_chunk()
            if status:
                print(f"[gdrive] Upload {local_path.name}: {int(status.progress() * 100)}%")
        return response

    def move_file(self, file_id: str, from_parent_id: str, to_parent_id: str) -> dict:
        return (
            self.service.files()
            .update(
                fileId=file_id,
                addParents=to_parent_id,
                removeParents=from_parent_id,
                fields="id, parents",
            )
            .execute()
        )
