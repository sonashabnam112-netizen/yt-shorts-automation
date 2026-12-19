"""Telegram Bot API helper for progress updates, media delivery, and retry buttons."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable, Optional

import requests

TELEGRAM_MAX_BOT_FILE_BYTES = 49 * 1024 * 1024  # 50 MB Telegram Bot API limit (keep 1 MB safety margin)

AR_SHORT_CODE = {
    "9x16": "0",
    "4x5": "1",
    "1x1": "2",
    "16x9": "3",
}
FT_SHORT_CODE = {"single": "0", "split": "1", "off": "2", "fixed_split": "3"}
ST_SHORT_CODE = {
    "crop": "0",
    "blur": "1",
    "cards": "2",
    "glass": "3",
    "glass_ui": "4",
    "collage": "5",
    "retro_os": "6",
    "debate_glow": "7",
    "tilted_bento": "8",
    "reaction_pip": "9",
    "neon_seam": "a",
    "matte_square": "b",
    "cinema_shutter": "c",
    "white_cutout": "d",
    "hook_bar": "e",
}
CAP_LANG_CODE = {"english": "0", "hinglish": "1", "off": "2"}
CAP_STYLE_CODE = {
    "hormozi": "0",
    "neon_green": "1",
    "gold_tier": "2",
    "red_script": "3",
    "gold_italic": "4",
    "red_callout": "5",
    "burgundy_box": "6",
    "clean_doc": "7",
    "marker_lavender": "8",
    "glide_red": "9",
    "chip_yellow": "a",
    "sticker": "b",
    "comic_bubble": "c",
    "bouncing_dot": "d",
    "doodle_spark": "e",
    "handwritten_wave": "f",
    "decode": "g",
    "baby_steps": "h",
    "youshaei": "i",
    "glitch_3d": "j",
    "retro_3d": "k",
    "beasty": "l",
    "popline": "m",
    "typewriter": "n",
    "font_shuffle": "p",
    "highlighter_box": "q",
    "deep_diver": "r",
    "breathe": "s",
    "backdrop": "t",
    "stack_cut": "u",
    "pod_magenta": "v",
    "crossline": "w",
    "off": "o",
}


class TelegramNotifier:
    """Sends status updates, finished Shorts, metadata.txt, and retry alerts."""

    def __init__(self, bot_token: str, default_chat_id: str) -> None:
        self.base_url = f"https://api.telegram.org/bot{bot_token}"
        self.default_chat_id = str(default_chat_id)

    def _post_with_retry(self, label: str, fn: Callable[[], requests.Response], attempts: int = 4) -> Optional[requests.Response]:
        for attempt in range(1, attempts + 1):
            try:
                resp = fn()
                if resp.ok:
                    return resp
                if resp.status_code not in (429, 500, 502, 503, 504):
                    print(f"[telegram] {label} warning: {resp.status_code} {resp.text[:300]}")
                    return resp
                print(f"[telegram] {label} transient HTTP {resp.status_code} (attempt {attempt}/{attempts})")
            except requests.RequestException as exc:
                print(f"[telegram] {label} network error (attempt {attempt}/{attempts}): {exc}")
            if attempt < attempts:
                time.sleep(attempt * 2)
        return None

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

        self._post_with_retry(
            "sendMessage",
            lambda: requests.post(f"{self.base_url}/sendMessage", data=payload, timeout=30),
        )

    def send_document(self, file_path: Path, caption: str = "", chat_id: Optional[str] = None) -> bool:
        if file_path.stat().st_size > TELEGRAM_MAX_BOT_FILE_BYTES:
            return False

        def _do_post() -> requests.Response:
            with open(file_path, "rb") as fh:
                return requests.post(
                    f"{self.base_url}/sendDocument",
                    data={"chat_id": str(chat_id or self.default_chat_id), "caption": caption[:1000]},
                    files={"document": (file_path.name, fh)},
                    timeout=120,
                )

        resp = self._post_with_retry("sendDocument", _do_post)
        return bool(resp and resp.ok)

    def send_video(self, video_path: Path, caption: str = "", chat_id: Optional[str] = None) -> bool:
        if video_path.stat().st_size > TELEGRAM_MAX_BOT_FILE_BYTES:
            print(f"[telegram] Skipping direct upload ({video_path.name} exceeds 49 MB limit)")
            return False

        def _do_post() -> requests.Response:
            with open(video_path, "rb") as fh:
                return requests.post(
                    f"{self.base_url}/sendVideo",
                    data={
                        "chat_id": str(chat_id or self.default_chat_id),
                        "caption": caption[:1000],
                        "supports_streaming": "true",
                    },
                    files={"video": (video_path.name, fh, "video/mp4")},
                    timeout=180,
                )

        resp = self._post_with_retry("sendVideo", _do_post)
        return bool(resp and resp.ok)

    def send_error_with_retry(
        self,
        error_text: str,
        file_id: str,
        aspect_ratio: str,
        face_tracking: str,
        caption_mode: str,
        chat_id: Optional[str] = None,
        visual_style: str = "crop",
        kinetic_extras: bool = True,
        test_run: bool = False,
    ) -> None:
        from src.config import parse_caption_mode

        ar_c = AR_SHORT_CODE.get(aspect_ratio, "0")
        ft_c = FT_SHORT_CODE.get(face_tracking, "0")
        st_c = ST_SHORT_CODE.get(visual_style, "0")
        lang, c_style = parse_caption_mode(caption_mode)
        lc = CAP_LANG_CODE.get(lang, "0")
        sc = CAP_STYLE_CODE.get(c_style, "0")
        kc = "1" if kinetic_extras else "0"
        rc = "1" if test_run else "0"
        cb_data = f"r|{ar_c}|{ft_c}|{st_c}|{lc}{sc}|{kc}{rc}|{file_id}"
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
