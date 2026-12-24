"""Modular FFmpeg editing engine: cut, aspect-ratio/face-track, captions, and extensible post-hooks."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Optional

from src.analyzer import ViralClip
from src.captions import generate_ass_subtitles
from src.pillow_captions import PILLOW_STYLES, render_pillow_caption_overlay
from src.config import (
    ASPECT_RATIOS,
    BUILTIN_FONT_FILES,
    EDITING_PRESETS,
    EditingPreset,
    Settings,
    hex_to_ass_bgr,
    hex_to_rgb,
    parse_caption_mode,
    resolve_aspect_and_style,
)
from src.face_tracker import (
    apply_universal_frame_effects,
    render_card_layout,
    render_collage_layout,
    render_debate_glow_layout,
    render_editorial_frame_layout,
    render_glass_layout,
    render_neon_seam_layout,
    render_reaction_pip_layout,
    render_retro_os_layout,
    render_tilted_bento_layout,
    render_tracked_crop,
)
from src.transcriber import (
    TranscriptResult,
    TranscriptSegment,
    WordTimestamp,
    build_smart_retimed_timeline,
    get_clip_caption_words,
    maybe_transliterate_to_hinglish,
)

TELEGRAM_MAX_BYTES = 48 * 1024 * 1024


def _resolve_selected_font(settings: Settings) -> tuple[Optional[str], Optional[str]]:
    """Return (ass_family_name, font_filename_in_assets) for built-in or uploaded custom fonts."""
    choice = (settings.font_choice or "auto").strip()
    if not choice or choice == "auto":
        return None, None
    key = choice.lower()
    if key in BUILTIN_FONT_FILES:
        fname, fam = BUILTIN_FONT_FILES[key]
        return fam, fname
    cand = settings.assets_dir / "fonts" / Path(choice).name
    if cand.exists():
        try:
            from PIL import ImageFont

            fam, _ = ImageFont.truetype(str(cand), 40).getname()
            if fam:
                return fam, cand.name
        except Exception:
            pass
        return cand.stem, cand.name
    return None, None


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


def _apply_smart_pacing_cut(input_clip: Path, output_clip: Path, ops: list[dict]) -> Path:
    """Apply keep/pause timeline operations in one FFmpeg concat pass (removes >0.25s silences & fillers + adds punchline beat)."""
    groups: list[tuple[float, float, float]] = []
    for op in ops:
        if op.get("type") == "keep":
            groups.append((float(op["src_start"]), float(op["src_end"]), 0.0))
        elif op.get("type") == "pause" and groups:
            s, e, p = groups[-1]
            groups[-1] = (s, e, p + float(op["duration"]))

    if not groups:
        return input_clip

    fc_lines: list[str] = []
    concat_in: list[str] = []
    for idx, (s, e, pause_d) in enumerate(groups):
        seg_dur = max(0.05, e - s)
        v_chain = f"[0:v]trim=start={s:.4f}:end={e:.4f},setpts=PTS-STARTPTS"
        a_chain = f"[0:a]atrim=start={s:.4f}:end={e:.4f},asetpts=PTS-STARTPTS"
        if pause_d > 0.02:
            v_chain += f",tpad=stop_duration={pause_d:.3f}:stop_mode=clone"
            a_chain += f",apad=pad_dur={pause_d:.3f},atrim=0:{seg_dur + pause_d:.4f}"
        fc_lines.append(f"{v_chain}[v{idx}]")
        fc_lines.append(f"{a_chain}[a{idx}]")
        concat_in.append(f"[v{idx}][a{idx}]")

    fc_lines.append(f"{''.join(concat_in)}concat=n={len(groups)}:v=1:a=1[vout][aout]")
    _run_ffmpeg(
        [
            "-i",
            str(input_clip),
            "-filter_complex",
            ";".join(fc_lines),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(output_clip),
        ],
        "smart_pacing",
    )
    return output_clip


def _apply_ffmpeg_aspect(
    input_clip: Path,
    output_clip: Path,
    aspect_ratio: str,
    visual_style: str,
    width: int,
    height: int,
    clean_logos: str = "smart_zoom",
) -> None:
    # Smart-zoom crop removes corner sponsor watermarks (e.g. RS PGX) & bottom promo banners cleanly
    pre_crop = "crop=iw*0.84:ih*0.82:iw*0.08:ih*0.05," if clean_logos == "smart_zoom" else ""
    if visual_style == "blur":
        vf = (
            f"[0:v]{pre_crop}split=2[bg][fg];"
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
            f"{pre_crop}"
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
            f"{pre_crop}"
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
    tracks: list[Path] = []
    for ext in ("*.mp3", "*.wav", "*.m4a", "*.aac", "*.ogg", "*.flac"):
        tracks.extend(sorted(music_dir.glob(ext)))
    return tracks[0] if tracks else None


def _apply_overlays_and_finalize(
    input_clip: Path,
    output_clip: Path,
    ass_path: Optional[Path],
    preset: EditingPreset,
    settings: Settings,
    bg_music_track: Optional[Path] = None,
) -> None:
    """Burn ASS captions/hook, apply fade reveal, optional watermark & background music (with dynamic ducking)."""
    filters: list[str] = []
    if settings.reveal_effect == "fade" and not settings.no_black_intro:
        filters.append("fade=t=in:st=0:d=0.55")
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

    bg_track = bg_music_track if (bg_music_track and bg_music_track.exists()) else (_find_optional_bg_music(settings) if preset.bg_music_volume > 0 else None)
    if preset.bg_music_volume <= 0:
        bg_track = None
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
        if settings.bgm_duck:
            fc_parts.append(
                f"{voice_src}aresample=48000,aformat=channel_layouts=stereo,asplit=2[vmain][vsc];"
                f"[1:a]afade=t=in:st=0:d=0.45,volume={preset.bg_music_volume:.3f},aresample=48000,aformat=channel_layouts=stereo[bgmraw];"
                f"[bgmraw][vsc]sidechaincompress=threshold=0.015:ratio=6:attack=60:release=450:makeup=1[bgd];"
                f"[vmain][bgd]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
            )
        else:
            fc_parts.append(
                f"{voice_src}aresample=48000,aformat=channel_layouts=stereo[vmain];"
                f"[1:a]afade=t=in:st=0:d=0.45,volume={preset.bg_music_volume:.3f},aresample=48000,aformat=channel_layouts=stereo[bgm];"
                f"[vmain][bgm]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[aout]"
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
    bg_music_track: Optional[Path] = None,
) -> Path:
    """End-to-end rendering of a single ViralClip."""
    aspect_ratio, visual_style = resolve_aspect_and_style(aspect_ratio, visual_style)
    is_glass = visual_style in ("glass", "glass_ui")
    is_collage = visual_style == "collage"
    is_editorial = visual_style in ("matte_square", "cinema_shutter", "white_cutout", "hook_bar")
    show_glass_player = visual_style == "glass_ui"

    caption_lang, caption_style = parse_caption_mode(caption_mode)
    if visual_style == "retro_os":
        preset = replace(
            EDITING_PRESETS["minimal_light"],
            primary_color_ass="&H00161414&",
            highlight_color_ass="&H00FF007C&",
            uppercase_captions=True,
            bold_base=True,
            active_pop_scale=110,
            words_per_caption_group=3,
        )
    elif visual_style == "white_cutout":
        preset = replace(
            EDITING_PRESETS["minimal_light"],
            primary_color_ass="&H00161414&",
            highlight_color_ass="&H0014145C&",
            uppercase_captions=False,
            bold_base=False,
            words_per_caption_group=3,
        )
    elif is_glass:
        preset = EDITING_PRESETS["minimal_dark" if caption_style == "clean_doc" else "glass_neon"]
    elif is_collage:
        base_col = EDITING_PRESETS["collage_ink"]
        preset = replace(base_col, uppercase_captions=False, active_pop_scale=104) if caption_style == "clean_doc" else base_col
    elif caption_style == "clean_doc":
        preset = EDITING_PRESETS["minimal_light" if visual_style == "cards" else "minimal_dark"]
    elif visual_style == "cards":
        preset = replace(
            EDITING_PRESETS["minimal_light"],
            primary_color_ass="&H001A1816&",
            highlight_color_ass="&H00325AC8&",
            bold_base=True,
            uppercase_captions=True,
            words_per_caption_group=3,
        )
    else:
        preset = settings.get_preset()

    size_mul = {"sm": 0.82, "md": 1.0, "lg": 1.22}.get(settings.caption_size, 1.0)
    ass_font_fam, custom_font_file = _resolve_selected_font(settings)
    fcol_ass = hex_to_ass_bgr(settings.font_color)
    fhl_ass = hex_to_ass_bgr(settings.font_hl_color)
    fout_ass = hex_to_ass_bgr(settings.font_outline_color)
    bold_ovr = True if settings.font_bold == "on" else (False if settings.font_bold == "off" else preset.bold_base)
    preset = replace(
        preset,
        font_name=ass_font_fam or preset.font_name,
        font_size=max(24, int(round(preset.font_size * size_mul))),
        primary_color_ass=fcol_ass or preset.primary_color_ass,
        highlight_color_ass=fhl_ass or preset.highlight_color_ass,
        outline_color_ass=fout_ass or preset.outline_color_ass,
        outline_width=settings.font_outline if settings.font_outline >= 0 else preset.outline_width,
        shadow_depth=settings.font_shadow if settings.font_shadow >= 0 else preset.shadow_depth,
        bold_base=bold_ovr,
        watermark_text=settings.watermark_text or preset.watermark_text,
        enable_loudnorm=settings.enable_loudnorm,
        bg_music_volume=(settings.bgm_volume if settings.bgm_mode != "off" else preset.bg_music_volume),
    )

    spec = ASPECT_RATIOS.get(aspect_ratio, ASPECT_RATIOS["9x16"])

    clip_work = out_dir / f"tmp_clip_{clip.index:02d}"
    clip_work.mkdir(parents=True, exist_ok=True)

    raw_cut = clip_work / "01_cut.mp4"
    reframed = clip_work / "02_reframed.mp4"
    final_mp4 = out_dir / clip.filename

    # 1. Cut raw segment first (so face tracking & Whisper only touch ~45s)
    _cut_raw_segment(source_video, raw_cut, clip.start_sec, clip.duration)

    # 1b. Smart Retention Pacing: strip fillers/stutters, trim >0.25s silences & add 0.45s punchline beat
    effective_dur = clip.duration
    words: list[WordTimestamp] = []
    segs: list[TranscriptSegment] = []
    want_smart_pace = settings.trim_silences or settings.remove_fillers or settings.punchline_pause
    need_words = (caption_lang != "off" and caption_style != "off") or want_smart_pace
    if need_words:
        words, segs = get_clip_caption_words(raw_cut, clip.start_sec, clip.end_sec, transcript, settings)
        if want_smart_pace and words:
            words, segs, pacing_ops = build_smart_retimed_timeline(
                words,
                segs,
                clip.duration,
                punchline_quote=getattr(clip, "punchline_quote", ""),
                trim_silences=settings.trim_silences,
                remove_fillers=settings.remove_fillers,
                punchline_pause=settings.punchline_pause,
            )
            if pacing_ops:
                paced_cut = clip_work / "01b_paced.mp4"
                raw_cut = _apply_smart_pacing_cut(raw_cut, paced_cut, pacing_ops)
                effective_dur = pacing_ops[-1]["dst_end"]

    # 2. Aspect ratio + style + optional face tracking
    card_is_split: list[bool] = []
    card_fps = 30.0
    layout_meta: dict = {}
    simple_renderers = {
        "cards": render_card_layout,
        "collage": render_collage_layout,
        "retro_os": render_retro_os_layout,
        "debate_glow": render_debate_glow_layout,
        "tilted_bento": render_tilted_bento_layout,
        "reaction_pip": render_reaction_pip_layout,
        "neon_seam": render_neon_seam_layout,
    }
    want_hook_bar = settings.hook_mode in ("on", "custom") or (
        settings.hook_mode == "auto"
        and (
            (settings.no_black_intro and not is_collage and not show_glass_player and visual_style != "cinema_shutter")
            or visual_style == "hook_bar"
            or (caption_style in ("neon_green", "gold_tier") and visual_style in ("crop", "blur"))
        )
    )
    if is_glass:
        _, card_is_split, card_fps, layout_meta = render_glass_layout(
            raw_cut, reframed, spec.width, spec.height, face_tracking, show_player_ui=show_glass_player
        )
    elif is_editorial:
        raw_pool = " ".join([*(clip.callout_pairs[:2] or []), clip.hook_overlay or "", clip.title or ""]).upper().split()
        hero_w = next((w.strip(".,!?:;\"'") for w in raw_pool if len(w.strip(".,!?:;\"'")) >= 5), "MINDSET")
        _, card_is_split, card_fps, layout_meta = render_editorial_frame_layout(
            raw_cut,
            reframed,
            spec.width,
            spec.height,
            face_tracking,
            visual_style,
            hero_word=hero_w,
            show_depth_intro=(settings.kinetic_extras and visual_style in ("matte_square", "hook_bar") and face_tracking in ("single", "off")),
            assets_dir=settings.assets_dir,
            has_top_hook=want_hook_bar,
        )
    elif visual_style in simple_renderers:
        _, card_is_split, card_fps, layout_meta = simple_renderers[visual_style](
            raw_cut, reframed, spec.width, spec.height, face_tracking
        )
    elif visual_style == "crop" and face_tracking in ("single", "split", "fixed_split"):
        render_tracked_crop(raw_cut, reframed, spec.width, spec.height, face_tracking)
    else:
        _apply_ffmpeg_aspect(
            raw_cut,
            reframed,
            aspect_ratio,
            visual_style,
            spec.width,
            spec.height,
            clean_logos=settings.clean_logos,
        )

    # 2b. Universal post-reframe filters (reveal, VFX, pattern interrupts, logo cleanup, rounded corners, border, color grade)
    reframed = apply_universal_frame_effects(
        reframed,
        clip_work / "02b_fx.mp4",
        spec.width,
        spec.height,
        reveal=settings.reveal_effect,
        corner_radius=settings.corner_radius,
        color_grade=settings.color_grade,
        vfx=settings.vfx_effect,
        border=settings.frame_border,
        pattern_interrupt=settings.pattern_interrupt,
        clean_logos=settings.clean_logos,
        no_black_intro=settings.no_black_intro,
    )

    # 3. Captions + Kinetic Typography + UI Overlays + Final Export
    ass_path: Optional[Path] = None
    has_style_chrome = show_glass_player or is_collage or want_hook_bar or visual_style in ("cinema_shutter", "matte_square", "white_cutout")
    if caption_lang != "off" or has_style_chrome:
        if caption_lang != "off" and caption_style != "off":
            # Auto-convert any Hindi/Urdu script to Roman Hinglish while leaving English untouched
            words, segs = maybe_transliterate_to_hinglish(words, segs, settings)
            if settings.caption_case == "upper":
                words = [WordTimestamp(word=w.word.upper(), start=w.start, end=w.end) for w in words]
                segs = [TranscriptSegment(start=s.start, end=s.end, text=s.text.upper(), words=words) for s in segs]
            elif settings.caption_case == "lower":
                words = [WordTimestamp(word=w.word.lower(), start=w.start, end=w.end) for w in words]
                segs = [TranscriptSegment(start=s.start, end=s.end, text=s.text.lower(), words=words) for s in segs]
        else:
            words, segs = ([], [])

        pos_y_fn = None
        if settings.caption_position in ("top", "mid", "low"):
            pos_frac = {"top": 0.22, "mid": 0.50, "low": 0.78}[settings.caption_position]
            fixed_cy = int(round(spec.height * pos_frac))
            pos_y_fn = lambda _t, y=fixed_cy: y
            align, margin_v = 5, 0
        elif is_collage:
            cap_y = int(layout_meta.get("cap_y", int(spec.height * 0.895)))
            pos_y_fn = lambda _t, y=cap_y: y
            align, margin_v = 5, 0
        elif "y_split" in layout_meta or "y_single" in layout_meta:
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

        top_accent = "&H004538F0&" if caption_style == "neon_green" else "&H004CC8FF&"
        top_hook_txt = (
            settings.custom_hook_text
            if (settings.hook_mode == "custom" and settings.custom_hook_text)
            else (clip.hook_overlay or clip.title)
        )
        outro_txt = (clip.hook_overlay or clip.title) if (settings.kinetic_extras and visual_style in ("cinema_shutter", "matte_square", "white_cutout")) else ""
        footer_txt = "Save for later" if visual_style == "cinema_shutter" else ""

        ass_path = generate_ass_subtitles(
            clip_work / "captions.ass",
            spec.width,
            spec.height,
            words,
            segs,
            clip.hook_overlay,
            preset,
            caption_style=caption_style if (caption_lang != "off") else "off",
            alignment=align,
            margin_v_override=margin_v,
            pos_y_for_time=pos_y_fn,
            pos_x_override=layout_meta.get("cap_x"),
            power_words=clip.power_words,
            callout_pairs=clip.callout_pairs,
            glass_header=clip.title if show_glass_player else "",
            glass_duration_sec=effective_dur if show_glass_player else 0.0,
            glass_hdr_pos=layout_meta.get("hdr_pos", (562, 162)),
            glass_timer_pos=layout_meta.get("timer_pos", (760, 1747)),
            collage_header=(clip.hook_overlay or clip.title) if is_collage else "",
            collage_duration_sec=effective_dur if is_collage else 0.0,
            collage_hdr_pos=layout_meta.get("top_hdr_pos", (spec.width // 2, int(spec.height * 0.095))),
            top_hook_hdr=top_hook_txt if want_hook_bar else "",
            top_hook_duration=effective_dur if want_hook_bar else 0.0,
            top_hook_pos=layout_meta.get("top_hdr_pos", (spec.width // 2, int(spec.height * 0.11))),
            top_hook_accent_ass=top_accent,
            callout_top_y=layout_meta.get("callout_top_y"),
            footer_note=footer_txt,
            footer_duration=effective_dur if footer_txt else 0.0,
            footer_pos=layout_meta.get("footer_pos", (spec.width // 2, int(spec.height * 0.88))),
            outro_quote=outro_txt,
            outro_total_sec=effective_dur if outro_txt else 0.0,
            font_override=ass_font_fam,
            font_italic=settings.font_italic,
            font_spacing=settings.font_spacing,
            custom_colors=bool(fcol_ass or fhl_ass),
        )

        if caption_lang != "off" and caption_style in PILLOW_STYLES:
            pillow_out = clip_work / "03_pillow_caps.mp4"
            max_end = (effective_dur - 0.92) if (outro_txt and effective_dur > 2.2) else None
            render_pillow_caption_overlay(
                reframed,
                pillow_out,
                spec.width,
                spec.height,
                words,
                segs,
                caption_style,
                pos_y_for_time=pos_y_fn,
                pos_x_override=layout_meta.get("cap_x"),
                max_end_sec=max_end,
                assets_dir=settings.assets_dir,
                size_scale=size_mul,
                custom_font_file=custom_font_file,
                font_bold=settings.font_bold,
                text_rgb=hex_to_rgb(settings.font_color),
                hl_rgb=hex_to_rgb(settings.font_hl_color),
                outline_w=settings.font_outline,
                outline_rgb=hex_to_rgb(settings.font_outline_color),
            )
            reframed = pillow_out

    _apply_overlays_and_finalize(reframed, final_mp4, ass_path, preset, settings, bg_music_track=bg_music_track)
    return final_mp4
