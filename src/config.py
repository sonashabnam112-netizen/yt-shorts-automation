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
    "9x16": AspectSpec(1080, 1920, "9:16 Vertical"),
    "4x5": AspectSpec(1080, 1350, "4:5 Portrait"),
    "1x1": AspectSpec(1080, 1080, "1:1 Square"),
    "16x9": AspectSpec(1920, 1080, "16:9 Landscape"),
    # Backward-compatible aliases
    "9x16_crop": AspectSpec(1080, 1920, "9:16 Vertical"),
    "9x16_blur": AspectSpec(1080, 1920, "9:16 Vertical"),
    "9x16_cards": AspectSpec(1080, 1920, "9:16 Vertical"),
    "9x16_glass": AspectSpec(1080, 1920, "9:16 Vertical"),
    "9x16_glass_ui": AspectSpec(1080, 1920, "9:16 Vertical"),
    "9x16_collage": AspectSpec(1080, 1920, "9:16 Vertical"),
}

VISUAL_STYLES: dict[str, str] = {
    "crop": "Full Screen Crop",
    "blur": "Blur Background",
    "cards": "Warm Editorial Cards",
    "glass": "Glass Clean",
    "glass_ui": "Glass + Player Bar",
    "collage": "Paper Collage",
    "retro_os": "Retro OS Grid",
    "debate_glow": "Debate Glow",
    "tilted_bento": "Tilted Bento",
    "reaction_pip": "Reaction PiP",
    "neon_seam": "Neon Seam Pill",
    "matte_square": "Matte Square",
    "cinema_shutter": "Cinema Shutter",
    "white_cutout": "White Cutout Card",
    "hook_bar": "Dark Hook Bar",
}

CAPTION_STYLES: dict[str, str] = {
    "hormozi": "Hormozi Bold",
    "neon_green": "Neon Green Glow",
    "gold_tier": "Gold 2-Tier Glow",
    "red_script": "Red Script Kinetic",
    "gold_italic": "Gold + Italic Kinetic",
    "red_callout": "Red Callout + Micro",
    "burgundy_box": "Burgundy Box",
    "clean_doc": "Clean Doc Fade",
    "marker_lavender": "Lavender Marker",
    "glide_red": "Red Glide Pill",
    "chip_yellow": "Chip Highlight",
    "sticker": "Tilted Stickers",
    "comic_bubble": "Comic Bubble",
    "bouncing_dot": "Bouncing Dot",
    "doodle_spark": "Doodle Spark",
    "handwritten_wave": "Handwritten Wave",
    "decode": "Decode Matrix",
    "baby_steps": "Baby Steps Pink",
    "youshaei": "Youshaei Mint",
    "glitch_3d": "Glitch 3D",
    "retro_3d": "Retro 3D",
    "beasty": "Beasty Glow",
    "popline": "Popline Bar",
    "typewriter": "Typewriter Cursor",
    "font_shuffle": "Font Shuffle",
    "highlighter_box": "Highlighter Neon",
    "deep_diver": "Deep Diver Bar",
    "breathe": "Breathe Neon",
    "backdrop": "Cinema Backdrop",
    "stack_cut": "Stack Cut",
    "pod_magenta": "Pod Magenta",
    "crossline": "Crossline Stagger",
    "minimal": "Clean Minimal",
    "off": "Off",
}


def resolve_aspect_and_style(aspect_ratio: str, visual_style: str = "") -> tuple[str, str]:
    """Normalize (aspect_ratio, visual_style) while supporting legacy combined aspect_ratio strings."""
    legacy_map = {
        "9x16_crop": ("9x16", "crop"),
        "9x16_blur": ("9x16", "blur"),
        "9x16_cards": ("9x16", "cards"),
        "9x16_glass": ("9x16", "glass"),
        "9x16_glass_ui": ("9x16", "glass_ui"),
        "9x16_collage": ("9x16", "collage"),
    }
    ar = (aspect_ratio or "9x16").strip()
    st = (visual_style or "").strip()
    if ar in legacy_map:
        mapped_ar, mapped_st = legacy_map[ar]
        return mapped_ar, (st if st in VISUAL_STYLES else mapped_st)
    if ar not in ("9x16", "4x5", "1x1", "16x9"):
        ar = "9x16"
    if st not in VISUAL_STYLES:
        st = "crop"
    return ar, st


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
    uppercase_captions: bool = True
    active_pop_scale: int = 114
    bold_base: bool = True
    enable_loudnorm: bool = True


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
        uppercase_captions=True,
        active_pop_scale=114,
        bold_base=True,
        enable_loudnorm=True,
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
        uppercase_captions=True,
        active_pop_scale=110,
        bold_base=True,
        enable_loudnorm=True,
    ),
    "minimal_light": EditingPreset(
        name="minimal_light",
        font_name="Noto Sans",
        font_size=50,
        primary_color_ass="&H00271811&",    # Dark Slate (#111827 in BGR)
        highlight_color_ass="&H00325AC8&",  # Warm Terracotta Accent (#C85A32 in BGR)
        outline_color_ass="&H00FFFFFF&",
        outline_width=0,
        shadow_depth=0,
        words_per_caption_group=5,
        caption_margin_v=360,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=False,
        active_pop_scale=102,
        bold_base=False,
        enable_loudnorm=True,
    ),
    "minimal_dark": EditingPreset(
        name="minimal_dark",
        font_name="Noto Sans",
        font_size=52,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H00F8BD38&",  # Sky Blue (#38BDF8 in BGR)
        outline_color_ass="&H00000000&",
        outline_width=3,
        shadow_depth=2,
        words_per_caption_group=5,
        caption_margin_v=300,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=False,
        active_pop_scale=100,
        bold_base=False,
        enable_loudnorm=True,
    ),
    "glass_neon": EditingPreset(
        name="glass_neon",
        font_name="Noto Sans",
        font_size=62,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H00EED322&",  # Neon Cyan (#22D3EE in BGR)
        outline_color_ass="&H00201018&",
        outline_width=2,
        shadow_depth=2,
        words_per_caption_group=3,
        caption_margin_v=0,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=True,
        active_pop_scale=108,
        bold_base=True,
        enable_loudnorm=True,
    ),
    "collage_ink": EditingPreset(
        name="collage_ink",
        font_name="DejaVu Sans",
        font_size=62,
        primary_color_ass="&H00161414&",    # Rich Ink Black (#141416 in BGR)
        highlight_color_ass="&H00E04F1A&",  # Cobalt Ink Blue (#1A4FE0 in BGR)
        outline_color_ass="&H00E6F0F4&",
        outline_width=0,
        shadow_depth=0,
        words_per_caption_group=3,
        caption_margin_v=0,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=True,
        active_pop_scale=110,
        bold_base=True,
        enable_loudnorm=True,
    ),
}


def parse_caption_mode(caption_mode: str) -> tuple[str, str]:
    """Return (language, caption_style) from encoded strings like 'english:red_script' or legacy values."""
    raw = (caption_mode or "english:hormozi").strip().lower()
    if raw == "off" or raw.endswith(":off"):
        return "off", "off"
    if ":" in raw:
        lang, st = raw.split(":", 1)
        lang = lang.strip() or "english"
        st = st.strip() or "hormozi"
        if st == "minimal":
            st = "clean_doc"
        return lang, (st if st in CAPTION_STYLES else "hormozi")
    if raw.endswith("_minimal"):
        return raw.removesuffix("_minimal"), "clean_doc"
    if raw.endswith("_hormozi"):
        return raw.removesuffix("_hormozi"), "hormozi"
    return raw, "hormozi"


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
    test_run: bool
    kinetic_extras: bool

    work_dir: Path
    assets_dir: Path

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parent.parent
        work_dir = Path(os.getenv("WORK_DIR", root / "work"))
        work_dir.mkdir(parents=True, exist_ok=True)
        run_mode = os.getenv("INPUT_RUN_MODE", os.getenv("RUN_MODE", "full")).strip().lower()
        k_extras = os.getenv("INPUT_KINETIC_EXTRAS", os.getenv("KINETIC_EXTRAS", "on")).strip().lower()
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
            groq_whisper_model=os.getenv("GROQ_WHISPER_MODEL", "whisper-large-v3").strip(),
            telegram_bot_token=os.environ["TELEGRAM_BOT_TOKEN"].strip(),
            allowed_telegram_user_id=os.environ["ALLOWED_TELEGRAM_USER_ID"].strip(),
            max_clips=int(os.getenv("MAX_CLIPS", "0") or 0),
            min_clip_sec=int(os.getenv("MIN_CLIP_SEC", "25")),
            max_clip_sec=int(os.getenv("MAX_CLIP_SEC", "70")),
            editing_preset=os.getenv("EDITING_PRESET", "hormozi_default").strip(),
            test_run=(run_mode == "test"),
            kinetic_extras=(k_extras not in ("off", "false", "0", "no")),
            work_dir=work_dir,
            assets_dir=root / "assets",
        )

    def get_preset(self) -> EditingPreset:
        return EDITING_PRESETS.get(self.editing_preset, EDITING_PRESETS["hormozi_default"])
