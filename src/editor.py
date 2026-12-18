"""Modular FFmpeg editing engine: cut, aspect-ratio/face-track, captions, and extensible post-hooks."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Optional

from src.analyzer import ViralClip
from src.captions import generate_ass_subtitles
from src.config import (
    ASPECT_RATIOS,
    EDITING_PRESETS,
    EditingPreset,
    Settings,
    parse_caption_mode,
    resolve_aspect_and_style,
)
from src.face_tracker import (
    render_card_layout,
    render_collage_layout,
    render_glass_layout,
    render_tracked_crop,
)
from src.transcriber import (
    TranscriptResult,
    get_clip_caption_words,
    maybe_transliterate_to_hinglish,
)

TELEGRAM_MAX_BYTES = 48 * 1024 * 1024


def _run_ffmpeg(args: list[str], label: str) -> None:
    cmd = ["ffmpeg", "-y", *args]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"FFmpeg [{label}] failed:\n{res.stderr[-800:]}")


def _cut_raw_segment(source_video: Path, dest_clip: Path, start_sec: float, duration_sec: float) -> None:
    pre_seek = max(0.0, start_sec - 2.0)
    fine_seek = max(0.0, start_sec - pre_seek)
    _run_ffmpeg(
        [
            "-ss",
            f"{pre_seek:.3f}",
            "-i",
            str(source_video),
            "-ss",
            f"{fine_seek:.3f}",
            "-t",
            f"{duration_sec:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "19",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-avoid_negative_ts",
            "make_zero",
            str(dest_clip),
        ],
        "cut_segment",
    )


def _apply_ffmpeg_aspect(
    input_clip: Path,
    output_clip: Path,
    aspect_ratio: str,
    visual_style: str,
    width: int,
    height: int,
) -> None:
    if visual_style == "blur":
        vf = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height},boxblur=25:4,eq=brightness=-0.08[bg_blur];"
            f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease[fg_scaled];"
            f"[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2"
        )
        _run_ffmpeg(
            [
                "-i",
                str(input_clip),
                "-filter_complex",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                str(output_clip),
            ],
            "aspect_blur",
        )
    elif aspect_ratio == "16x9":
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
        )
        _run_ffmpeg(
            [
                "-i",
                str(input_clip),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                str(output_clip),
            ],
            "aspect_16x9",
        )
    else:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}"
        )
        _run_ffmpeg(
            [
                "-i",
                str(input_clip),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "copy",
                str(output_clip),
            ],
            f"aspect_{aspect_ratio}",
        )


def _find_optional_bg_music(settings: Settings) -> Optional[Path]:
    music_dir = settings.assets_dir / "music"
    if not music_dir.exists():
        return None
    tracks = sorted(music_dir.glob("*.mp3")) + sorted(music_dir.glob("*.wav"))
    return tracks[0] if tracks else None


def _apply_overlays_and_finalize(
    input_clip: Path,
    output_clip: Path,
    ass_path: Optional[Path],
    preset: EditingPreset,
    settings: Settings,
) -> None:
    """Burn ASS captions/hook, apply optional watermark & background music, compress cleanly."""
    filters: list[str] = []
    if ass_path is not None:
        # Escape path characters for FFmpeg ass filter
        escaped_ass = str(ass_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        fonts_dir = str((settings.assets_dir / "fonts")).replace("\\", "/").replace(":", "\\:")
        filters.append(f"ass='{escaped_ass}':fontsdir='{fonts_dir}'")

    if preset.watermark_text:
        safe_wm = preset.watermark_text.replace(":", "\\:").replace("'", "\\'")
        filters.append(
            f"drawtext=text='{safe_wm}':fontcolor=white@0.65:fontsize=28:x=w-tw-30:y=h-th-30"
        )

    bg_track = _find_optional_bg_music(settings) if preset.bg_music_volume > 0 else None
    af_voice = "loudnorm=I=-14:TP=-1.5:LRA=11" if preset.enable_loudnorm else ""

    if bg_track is not None:
        fc_parts: list[str] = []
        v_map = "0:v"
        if filters:
            fc_parts.append(f"[0:v]{','.join(filters)}[vout]")
            v_map = "[vout]"
        voice_src = "[0:a]"
        if af_voice:
            fc_parts.append(f"[0:a]{af_voice}[va]")
            voice_src = "[va]"
        fc_parts.append(
            f"[1:a]volume={preset.bg_music_volume:.3f}[bgm];"
            f"{voice_src}[bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        _run_ffmpeg(
            [
                "-i",
                str(input_clip),
                "-stream_loop",
                "-1",
                "-i",
                str(bg_track),
                "-filter_complex",
                ";".join(fc_parts),
                "-map",
                v_map,
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-maxrate",
                "3400k",
                "-bufsize",
                "6800k",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_clip),
            ],
            "finalize_with_bgm",
        )
    else:
        cmd = ["-i", str(input_clip)]
        if filters:
            cmd.extend(["-vf", ",".join(filters)])
        if af_voice:
            cmd.extend(["-af", af_voice])
        cmd.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-maxrate",
                "3400k",
                "-bufsize",
                "6800k",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_clip),
            ]
        )
        _run_ffmpeg(cmd, "finalize")

    # Safety re-encode if final video somehow exceeds Telegram 48 MB limit
    if output_clip.stat().st_size > TELEGRAM_MAX_BYTES:
        tmp_small = output_clip.with_suffix(".small.mp4")
        _run_ffmpeg(
            [
                "-i",
                str(output_clip),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "27",
                "-maxrate",
                "2400k",
                "-bufsize",
                "4800k",
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                str(tmp_small),
            ],
            "compress_telegram",
        )
        tmp_small.replace(output_clip)


def render_short_clip(
    source_video: Path,
    clip: ViralClip,
    transcript: TranscriptResult,
    aspect_ratio: str,
    face_tracking: str,
    caption_mode: str,
    out_dir: Path,
    settings: Settings,
    visual_style: str = "crop",
) -> Path:
    """End-to-end rendering of a single ViralClip."""
    aspect_ratio, visual_style = resolve_aspect_and_style(aspect_ratio, visual_style)
    is_glass = visual_style in ("glass", "glass_ui")
    is_collage = visual_style == "collage"
    show_glass_player = visual_style == "glass_ui"

    caption_lang, caption_style = parse_caption_mode(caption_mode)
    if is_glass:
        preset = EDITING_PRESETS["minimal_dark" if caption_style == "minimal" else "glass_neon"]
    elif is_collage:
        base_col = EDITING_PRESETS["collage_ink"]
        preset = replace(base_col, uppercase_captions=False, active_pop_scale=104) if caption_style == "minimal" else base_col
    elif caption_style == "minimal":
        preset = EDITING_PRESETS["minimal_light" if visual_style == "cards" else "minimal_dark"]
    else:
        preset = settings.get_preset()

    spec = ASPECT_RATIOS.get(aspect_ratio, ASPECT_RATIOS["9x16"])

    clip_work = out_dir / f"tmp_clip_{clip.index:02d}"
    clip_work.mkdir(parents=True, exist_ok=True)

    raw_cut = clip_work / "01_cut.mp4"
    reframed = clip_work / "02_reframed.mp4"
    final_mp4 = out_dir / clip.filename

    # 1. Cut raw segment first (so face tracking & Whisper only touch ~45s)
    _cut_raw_segment(source_video, raw_cut, clip.start_sec, clip.duration)

    # 2. Aspect ratio + style + optional face tracking
    card_is_split: list[bool] = []
    card_fps = 30.0
    layout_meta: dict = {}
    if is_glass:
        _, card_is_split, card_fps, layout_meta = render_glass_layout(
            raw_cut, reframed, spec.width, spec.height, face_tracking, show_player_ui=show_glass_player
        )
    elif is_collage:
        _, card_is_split, card_fps, layout_meta = render_collage_layout(
            raw_cut, reframed, spec.width, spec.height, face_tracking
        )
    elif visual_style == "cards":
        _, card_is_split, card_fps, layout_meta = render_card_layout(
            raw_cut, reframed, spec.width, spec.height, face_tracking
        )
    elif visual_style == "crop" and face_tracking in ("single", "split", "fixed_split"):
        render_tracked_crop(raw_cut, reframed, spec.width, spec.height, face_tracking)
    else:
        _apply_ffmpeg_aspect(raw_cut, reframed, aspect_ratio, visual_style, spec.width, spec.height)

    # 3. Captions + Glass/Collage UI Overlay + Final Export
    ass_path: Optional[Path] = None
    if caption_lang != "off" or show_glass_player or is_collage:
        words, segs = ([], [])
        if caption_lang != "off":
            words, segs = get_clip_caption_words(raw_cut, clip.start_sec, clip.end_sec, transcript, settings)
            # Auto-convert any Hindi/Urdu script to Roman Hinglish while leaving English untouched
            words, segs = maybe_transliterate_to_hinglish(words, segs, settings)

        pos_y_fn = None
        if is_collage:
            cap_y = int(layout_meta.get("cap_y", int(spec.height * 0.895)))
            pos_y_fn = lambda _t, y=cap_y: y
            align, margin_v = 5, 0
        elif is_glass or (visual_style == "cards" and card_is_split):
            y_split = int(layout_meta.get("y_split", spec.height // 2))
            y_single = int(layout_meta.get("y_single", int(spec.height * 0.78)))

            def _card_pos_y(t_sec: float) -> int:
                if not card_is_split:
                    return y_single
                f_idx = max(0, min(len(card_is_split) - 1, int(round(t_sec * card_fps))))
                return y_split if card_is_split[f_idx] else y_single

            pos_y_fn = _card_pos_y
            align, margin_v = 5, 0
        elif visual_style == "crop" and face_tracking in ("split", "fixed_split") and spec.height >= spec.width:
            align, margin_v = 5, 0  # Exact center divider line between top & bottom speakers
        else:
            align, margin_v = 2, None

        ass_path = generate_ass_subtitles(
            clip_work / "captions.ass",
            spec.width,
            spec.height,
            words,
            segs,
            clip.hook_overlay,
            preset,
            alignment=align,
            margin_v_override=margin_v,
            pos_y_for_time=pos_y_fn,
            glass_header=clip.title if show_glass_player else "",
            glass_duration_sec=clip.duration if show_glass_player else 0.0,
            glass_hdr_pos=layout_meta.get("hdr_pos", (562, 162)),
            glass_timer_pos=layout_meta.get("timer_pos", (760, 1747)),
            collage_header=(clip.hook_overlay or clip.title) if is_collage else "",
            collage_duration_sec=clip.duration if is_collage else 0.0,
            collage_hdr_pos=layout_meta.get("top_hdr_pos", (spec.width // 2, int(spec.height * 0.095))),
        )

    _apply_overlays_and_finalize(reframed, final_mp4, ass_path, preset, settings)
    return final_mp4
