"""Telegram Bot API helper for progress updates, media delivery, and retry buttons."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import requests

TELEGRAM_MAX_BOT_FILE_BYTES = 49 * 1024 * 1024  # 50 MB Telegram Bot API limit (keep 1 MB safety margin)

AR_SHORT_CODE = {
    "9x16_crop": "0",
    "9x16_blur": "1",
    "4x5": "2",
    "1x1": "3",
    "16x9": "4",
}
FT_SHORT_CODE = {"single": "0", "split": "1", "off": "2"}
CAP_SHORT_CODE = {"english": "0", "hinglish": "1", "off": "2"}


class TelegramNotifier:
    """Sends status updates, finished Shorts, metadata.txt, and retry alerts."""

    def __init__(self, bot_token: str, default_chat_id: str) -> None:
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        self.default_chat_id = str(default_chat_id)

    def send_message(
        self,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[dict] = None,
        parse_mode: Optional[str] = "HTML",
    ) -> None:
        payload: dict = {
            "chat_id": str(chat_id or self.default_chat_id),
            "text": text[:4000],
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = json.dumps(reply_markup)

        resp = requests.post(f"{self.base_url}/sendMessage", data=payload, timeout=30)
        if not resp.ok:
            print(f"[telegram] sendMessage warning: {resp.status_code} {resp.text}")

    def send_document(self, file_path: Path, caption: str = "", chat_id: Optional[str] = None) -> bool:
        if file_path.stat().st_size > TELEGRAM_MAX_BOT_FILE_BYTES:
            return False
        with open(file_path, "rb") as fh:
            resp = requests.post(
                f"{self.base_url}/sendDocument",
                data={"chat_id": str(chat_id or self.default_chat_id), "caption": caption[:1000]},
                files={"document": (file_path.name, fh)},
                timeout=120,
            )
        if not resp.ok:
            print(f"[telegram] sendDocument warning: {resp.status_code} {resp.text}")
            return False
        return True

    def send_video(self, video_path: Path, caption: str = "", chat_id: Optional[str] = None) -> bool:
        if video_path.stat().st_size > TELEGRAM_MAX_BOT_FILE_BYTES:
            print(f"[telegram] Skipping direct upload ({video_path.name} exceeds 49 MB limit)")
            return False
        with open(video_path, "rb") as fh:
            resp = requests.post(
                f"{self.base_url}/sendVideo",
                data={
                    "chat_id": str(chat_id or self.default_chat_id),
                    "caption": caption[:1000],
                    "supports_streaming": "true",
                },
                files={"video": (video_path.name, fh, "video/mp4")},
                timeout=180,
            )
        if not resp.ok:
            print(f"[telegram] sendVideo warning: {resp.status_code} {resp.text}")
            return False
        return True

    def send_error_with_retry(
        self,
        error_text: str,
        file_id: str,
        aspect_ratio: str,
        face_tracking: str,
        caption_mode: str,
        chat_id: Optional[str] = None,
    ) -> None:
        ar_c = AR_SHORT_CODE.get(aspect_ratio, "0")
        ft_c = FT_SHORT_CODE.get(face_tracking, "0")
        cp_c = CAP_SHORT_CODE.get(caption_mode, "0")
        cb_data = f"r|{ar_c}|{ft_c}|{cp_c}|{file_id}"
        if len(cb_data.encode("utf-8")) > 64:
            cb_data = "act:refresh"

        markup = {
            "inline_keyboard": [
                [
                    {"text": "🔄 Retry Job", "callback_data": cb_data},
                    {"text": "📂 Back to Videos", "callback_data": "act:refresh"},
                ]
            ]
        }
        self.send_message(
            f"❌ <b>Processing Failed</b>\n<pre>{_escape_html(error_text[:1500])}</pre>",
            chat_id=chat_id,
            reply_markup=markup,
            parse_mode="HTML",
        )


def _escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
