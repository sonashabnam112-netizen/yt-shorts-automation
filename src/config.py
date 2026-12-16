"""Central configuration, aspect ratios, and extensible editing presets."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class AspectSpec:
    width: int
    height: int
    label: str


ASPECT_RATIOS: dict[str, AspectSpec] = {
    "9x16_crop": AspectSpec(1080, 1920, "9:16 Zoom Crop"),
    "9x16_blur": AspectSpec(1080, 1920, "9:16 Blur BG"),
    "4x5": AspectSpec(1080, 1350, "4:5 Portrait"),
    "1x1": AspectSpec(1080, 1080, "1:1 Square"),
    "16x9": AspectSpec(1920, 1080, "16:9 Landscape"),
}


@dataclass(frozen=True)
class EditingPreset:
    """Extensible editing configuration. Add new presets here as needed."""

    name: str
    font_name: str
    font_size: int
    primary_color_ass: str      # ASS BGR hex: &HBBGGRR&
    highlight_color_ass: str    # Active spoken word color
    outline_color_ass: str
    outline_width: int
    shadow_depth: int
    words_per_caption_group: int
    caption_margin_v: int
    show_hook_banner: bool
    hook_duration_sec: float
    bg_music_volume: float      # 0.0 = off, e.g. 0.08 = subtle background music
    watermark_text: str         # Empty string = disabled


EDITING_PRESETS: dict[str, EditingPreset] = {
    "hormozi_default": EditingPreset(
        name="hormozi_default",
        font_name="Montserrat ExtraBold",
        font_size=74,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H0000FFFF&",  # Bright Yellow
        outline_color_ass="&H00000000&",
        outline_width=6,
        shadow_depth=3,
        words_per_caption_group=3,
        caption_margin_v=360,
        show_hook_banner=False,
        hook_duration_sec=3.2,
        bg_music_volume=0.0,
        watermark_text="",
    ),
    "clean_podcast": EditingPreset(
        name="clean_podcast",
        font_name="DejaVu Sans",
        font_size=62,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H0000FF99&",  # Mint Green
        outline_color_ass="&H00000000&",
        outline_width=4,
        shadow_depth=2,
        words_per_caption_group=4,
        caption_margin_v=260,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
    ),
}


@dataclass
class Settings:
    gdrive_client_id: str
    gdrive_client_secret: str
    gdrive_refresh_token: str
    raw_folder_id: str
    processed_folder_id: str
    ready_folder_id: str

    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_whisper_model: str

    telegram_bot_token: str
    allowed_telegram_user_id: str

    max_clips: int
    min_clip_sec: int
    max_clip_sec: int
    editing_preset: str

    work_dir: Path
    assets_dir: Path

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parent.parent
        work_dir = Path(os.getenv("WORK_DIR", root / "work"))
        work_dir.mkdir(parents=True, exist_ok=True)
        return cls(
            gdrive_client_id=os.environ["GDRIVE_CLIENT_ID"].strip(),
            gdrive_client_secret=os.environ["GDRIVE_CLIENT_SECRET"].strip(),
            gdrive_refresh_token=os.environ["GDRIVE_REFRESH_TOKEN"].strip(),
            raw_folder_id=os.environ["RAW_FOLDER_ID"].strip(),
            processed_folder_id=os.environ["PROCESSED_FOLDER_ID"].strip(),
            ready_folder_id=os.environ["READY_FOLDER_ID"].strip(),
            gemini_api_key=os.environ["GEMINI_API_KEY"].strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            groq_api_key=os.environ["GROQ_API_KEY"].strip(),
            groq_whisper_model=os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3-turbo").strip(),
            telegram_bot_token=os.environ["TELEGRAM_BOT_TOKEN"].strip(),
            allowed_telegram_user_id=os.environ["ALLOWED_TELEGRAM_USER_ID"].strip(),
            max_clips=int(os.getenv("MAX_CLIPS", "7")),
            min_clip_sec=int(os.getenv("MIN_CLIP_SEC", "25")),
            max_clip_sec=int(os.getenv("MAX_CLIP_SEC", "70")),
            editing_preset=os.getenv("EDITING_PRESET", "hormozi_default").strip(),
            work_dir=work_dir,
            assets_dir=root / "assets",
        )

    def get_preset(self) -> EditingPreset:
        return EDITING_PRESETS.get(self.editing_preset, EDITING_PRESETS["hormozi_default"])
