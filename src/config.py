"""Central configuration, aspect ratios, and extensible editing presets."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv

load_dotenv()

BUILTIN_FONT_FILES: dict[str, tuple[str, str]] = {
    "montserrat": ("Montserrat.ttf", "Montserrat"),
    "bebas": ("BebasNeue.ttf", "Bebas Neue"),
    "playfair": ("PlayfairDisplay-BoldItalic.ttf", "Playfair Display"),
    "dancing": ("DancingScript.ttf", "Dancing Script"),
    "courier": ("CourierPrime-Bold.ttf", "Courier Prime"),
    "jetbrains": ("JetBrainsMono.ttf", "JetBrains Mono"),
    "noto": ("NotoSans-Bold.ttf", "Noto Sans"),
}


def hex_to_ass_bgr(hex_str: str) -> str:
    """Convert '#RRGGBB' hex to ASS '&H00BBGGRR&' color string, or '' if invalid."""
    s = (hex_str or "").strip().lstrip("#")
    if len(s) != 6:
        return ""
    try:
        int(s, 16)
    except ValueError:
        return ""
    r, g, b = s[0:2], s[2:4], s[4:6]
    return f"&H00{b.upper()}{g.upper()}{r.upper()}&"


def hex_to_rgb(hex_str: str) -> Optional[tuple[int, int, int]]:
    """Convert '#RRGGBB' hex to (R, G, B) tuple, or None if invalid."""
    s = (hex_str or "").strip().lstrip("#")
    if len(s) != 6:
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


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
        font_size=82,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H0000FFFF&",  # Bright Yellow
        outline_color_ass="&H00000000&",
        outline_width=7,
        shadow_depth=4,
        words_per_caption_group=3,
        caption_margin_v=360,
        show_hook_banner=False,
        hook_duration_sec=3.2,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=True,
        active_pop_scale=116,
        bold_base=True,
        enable_loudnorm=True,
    ),
    "clean_podcast": EditingPreset(
        name="clean_podcast",
        font_name="DejaVu Sans",
        font_size=68,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H0000FF99&",  # Mint Green
        outline_color_ass="&H00000000&",
        outline_width=5,
        shadow_depth=3,
        words_per_caption_group=3,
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
        font_size=56,
        primary_color_ass="&H00271811&",    # Dark Slate (#111827 in BGR)
        highlight_color_ass="&H00325AC8&",  # Warm Terracotta Accent (#C85A32 in BGR)
        outline_color_ass="&H00FFFFFF&",
        outline_width=0,
        shadow_depth=0,
        words_per_caption_group=3,
        caption_margin_v=360,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=False,
        active_pop_scale=104,
        bold_base=True,
        enable_loudnorm=True,
    ),
    "minimal_dark": EditingPreset(
        name="minimal_dark",
        font_name="Noto Sans",
        font_size=58,
        primary_color_ass="&H00FFFFFF&",
        highlight_color_ass="&H00F8BD38&",  # Sky Blue (#38BDF8 in BGR)
        outline_color_ass="&H00000000&",
        outline_width=4,
        shadow_depth=3,
        words_per_caption_group=3,
        caption_margin_v=300,
        show_hook_banner=False,
        hook_duration_sec=3.0,
        bg_music_volume=0.0,
        watermark_text="",
        uppercase_captions=False,
        active_pop_scale=104,
        bold_base=True,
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
    reveal_effect: str = "none"
    corner_radius: int = 0
    color_grade: str = "natural"
    caption_position: str = "auto"
    caption_size: str = "md"
    caption_case: str = "auto"
    watermark_text: str = ""
    topic_focus: str = ""
    hook_mode: str = "auto"
    custom_hook_text: str = ""
    enable_loudnorm: bool = True
    vfx_effect: str = "none"
    frame_border: str = "none"
    font_choice: str = "auto"
    font_gdrive_id: str = ""
    font_bold: str = "auto"
    font_italic: str = "auto"
    font_color: str = ""
    font_hl_color: str = ""
    font_outline: int = -1
    font_outline_color: str = ""
    font_shadow: int = -1
    font_spacing: float = 0.0
    bgm_mode: str = "off"
    bgm_volume: float = 0.14
    bgm_duck: bool = True
    bgm_ids: tuple[str, ...] = ()
    no_black_intro: bool = True
    remove_fillers: bool = True
    trim_silences: bool = True
    punchline_pause: bool = True
    pattern_interrupt: bool = True
    clean_logos: str = "smart_zoom"

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(__file__).resolve().parent.parent
        work_dir = Path(os.getenv("WORK_DIR", root / "work"))
        work_dir.mkdir(parents=True, exist_ok=True)
        run_mode = os.getenv("INPUT_RUN_MODE", os.getenv("RUN_MODE", "full")).strip().lower()
        raw_studio = os.getenv("INPUT_STUDIO_CONFIG", os.getenv("INPUT_KINETIC_EXTRAS", os.getenv("KINETIC_EXTRAS", "on"))).strip()
        sc: dict = {}
        if raw_studio.startswith("{"):
            try:
                parsed = json.loads(raw_studio)
                if isinstance(parsed, dict):
                    sc = parsed
            except Exception:
                sc = {}
            k_raw = str(sc.get("kx", "on")).strip().lower()
        else:
            k_raw = raw_studio.lower()

        min_s = int(sc.get("min_s") or os.getenv("MIN_CLIP_SEC", "25"))
        max_s = int(sc.get("max_s") or os.getenv("MAX_CLIP_SEC", "70"))
        min_s = max(12, min(min_s, 120))
        max_s = max(min_s + 5, min(max_s, 180))
        max_c = int(sc.get("max_c") if sc.get("max_c") is not None else (os.getenv("MAX_CLIPS", "0") or 0))
        reveal = str(sc.get("reveal", "none")).strip().lower()
        if reveal not in ("none", "shutter", "fade", "slide", "zoom_in", "blur_in", "iris"):
            reveal = "none"
        corners = max(0, min(80, int(sc.get("corners", 0) or 0)))
        grade = str(sc.get("grade", "natural")).strip().lower()
        if grade not in ("natural", "moody", "vintage", "noir", "warm", "cool", "vivid"):
            grade = "natural"
        vfx = str(sc.get("vfx", "none")).strip().lower()
        if vfx not in ("none", "vignette", "grain", "cinema_fx", "ken_burns", "beat_flash", "scanlines"):
            vfx = "none"
        border = str(sc.get("border", "none")).strip().lower()
        if border not in ("none", "white", "gold", "neon"):
            border = "none"
        cap_pos = str(sc.get("cap_pos", "auto")).strip().lower()
        if cap_pos not in ("auto", "top", "mid", "low"):
            cap_pos = "auto"
        cap_size = str(sc.get("cap_size", "md")).strip().lower()
        if cap_size not in ("sm", "md", "lg"):
            cap_size = "md"
        cap_case = str(sc.get("cap_case", "auto")).strip().lower()
        if cap_case not in ("auto", "upper", "lower"):
            cap_case = "auto"
        hook_mode = str(sc.get("hook", "auto")).strip().lower()
        if hook_mode not in ("auto", "on", "off", "custom"):
            hook_mode = "auto"
        font_choice = Path(str(sc.get("font", "auto")).strip()).name or "auto"
        font_gdrive_id = str(sc.get("font_id", "")).strip()[:120]
        font_bold = str(sc.get("fbold", "auto")).strip().lower()
        if font_bold not in ("auto", "on", "off"):
            font_bold = "auto"
        font_italic = str(sc.get("fital", "auto")).strip().lower()
        if font_italic not in ("auto", "on", "off"):
            font_italic = "auto"
        font_color = str(sc.get("fcol", "")).strip()[:12]
        font_hl_color = str(sc.get("fhl", "")).strip()[:12]
        raw_out = sc.get("fout", -1)
        font_outline = max(-1, min(10, int(raw_out))) if raw_out not in (None, "") else -1
        font_outline_color = str(sc.get("fout_col", "")).strip()[:12]
        raw_shad = sc.get("fshad", -1)
        font_shadow = max(-1, min(8, int(raw_shad))) if raw_shad not in (None, "") else -1
        try:
            font_spacing = max(-3.0, min(12.0, float(sc.get("fsp", 0.0) or 0.0)))
        except Exception:
            font_spacing = 0.0

        bgm_mode = str(sc.get("bgm_mode", "off")).strip().lower()
        if bgm_mode not in ("off", "same", "rotate"):
            bgm_mode = "off"
        try:
            bgm_vol = max(0.0, min(0.60, float(sc.get("bgm_vol", 0.14))))
        except Exception:
            bgm_vol = 0.14
        bgm_duck = bool(sc.get("bgm_duck", True))
        raw_bgm_ids = sc.get("bgm_ids") or []
        bgm_ids = tuple(str(x).strip() for x in raw_bgm_ids if str(x).strip())[:15]
        no_black_intro = bool(sc.get("no_black", True))
        remove_fillers = bool(sc.get("fillers", True))
        trim_silences = bool(sc.get("trim_sil", True))
        punchline_pause = bool(sc.get("punch_pause", True))
        pattern_interrupt = bool(sc.get("pat_int", True))
        clean_logos = str(sc.get("logos", "smart_zoom")).strip().lower()
        if clean_logos not in ("off", "smart_zoom", "blur_zones"):
            clean_logos = "smart_zoom"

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
            max_clips=max(0, max_c),
            min_clip_sec=min_s,
            max_clip_sec=max_s,
            editing_preset=os.getenv("EDITING_PRESET", "hormozi_default").strip(),
            test_run=(run_mode == "test"),
            kinetic_extras=(k_raw not in ("off", "false", "0", "no")),
            work_dir=work_dir,
            assets_dir=root / "assets",
            reveal_effect=reveal,
            corner_radius=corners,
            color_grade=grade,
            caption_position=cap_pos,
            caption_size=cap_size,
            caption_case=cap_case,
            watermark_text=str(sc.get("wm", "")).strip()[:40],
            topic_focus=str(sc.get("focus", "")).strip()[:200],
            hook_mode=hook_mode,
            custom_hook_text=str(sc.get("hook_txt", "")).strip()[:60],
            enable_loudnorm=bool(sc.get("norm", True)),
            vfx_effect=vfx,
            frame_border=border,
            font_choice=font_choice,
            font_gdrive_id=font_gdrive_id,
            font_bold=font_bold,
            font_italic=font_italic,
            font_color=font_color,
            font_hl_color=font_hl_color,
            font_outline=font_outline,
            font_outline_color=font_outline_color,
            font_shadow=font_shadow,
            font_spacing=font_spacing,
            bgm_mode=bgm_mode,
            bgm_volume=bgm_vol,
            bgm_duck=bgm_duck,
            bgm_ids=bgm_ids,
            no_black_intro=no_black_intro,
            remove_fillers=remove_fillers,
            trim_silences=trim_silences,
            punchline_pause=punchline_pause,
            pattern_interrupt=pattern_interrupt,
            clean_logos=clean_logos,
        )

    def get_preset(self) -> EditingPreset:
        return EDITING_PRESETS.get(self.editing_preset, EDITING_PRESETS["hormozi_default"])
