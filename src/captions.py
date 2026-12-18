"""ASS subtitle generator: Hormozi word-by-word pop captions, phrase fallback, and top hook banner."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Callable, Optional

from src.config import EditingPreset
from src.transcriber import TranscriptSegment, WordTimestamp


def _ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    cs = int(round((s - int(s)) * 100))
    si = int(s)
    if cs >= 100:
        cs = 0
        si += 1
    return f"{h}:{m:02d}:{si:02d}.{cs:02d}"


def _esc_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _fmt_mmss(sec: int) -> str:
    m, s = divmod(max(0, sec), 60)
    return f"{m}:{s:02d}"


def generate_ass_subtitles(
    out_ass_path: Path,
    width: int,
    height: int,
    words: list[WordTimestamp],
    segments: list[TranscriptSegment],
    hook_text: str,
    preset: EditingPreset,
    alignment: int = 2,
    margin_v_override: Optional[int] = None,
    pos_y_for_time: Optional[Callable[[float], int]] = None,
    glass_header: str = "",
    glass_duration_sec: float = 0.0,
    glass_hdr_pos: tuple[int, int] = (562, 162),
    glass_timer_pos: tuple[int, int] = (760, 1747),
    collage_header: str = "",
    collage_duration_sec: float = 0.0,
    collage_hdr_pos: tuple[int, int] = (540, 180),
) -> Path:
    scale_factor = width / 1080.0
    cap_font_size = max(34, int(round(preset.font_size * scale_factor)))
    collage_hdr_size = max(46, int(round(82 * (height / 1920.0) if height >= width else 64 * scale_factor)))
    base_margin = preset.caption_margin_v if margin_v_override is None else margin_v_override
    cap_margin_v = 0 if alignment == 5 else max(60, int(round(base_margin * (height / 1920.0))))
    hook_font_size = max(32, int(round(52 * scale_factor)))
    hook_margin_v = max(70, int(round(160 * (height / 1920.0))))
    bold_flag = -1 if preset.bold_base else 0
    back_colour = "&H00000000&" if preset.outline_width == 0 and preset.shadow_depth == 0 else "&H80000000&"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{preset.font_name},{cap_font_size},{preset.primary_color_ass},&H000000FF,{preset.outline_color_ass},{back_colour},{bold_flag},0,0,0,100,100,0,0,1,{preset.outline_width},{preset.shadow_depth},{alignment},70,70,{cap_margin_v},1
Style: Hook,{preset.font_name},{hook_font_size},&H00000000,&H000000FF,&H0000FFFF,&H0000FFFF,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,{hook_margin_v},1
Style: GlassUI,Noto Sans,29,&H00F8F8FA&,&H000000FF,&H00000000&,&H00000000&,-1,0,0,0,100,100,1.2,0,1,0,0,5,10,10,0,1
Style: CollageHdr,DejaVu Sans,{collage_hdr_size},&H00161414&,&H000000FF,&H00E6F0F4&,&H00000000&,-1,0,0,0,86,100,2.0,0,1,0,0,5,30,30,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    if collage_duration_sec > 0.0 and collage_header.strip():
        chx, chy = collage_hdr_pos
        words_hdr = collage_header.strip().upper().split()[:4]
        clean_col_hdr = " ".join(words_hdr)
        if len(clean_col_hdr) > 24:
            clean_col_hdr = textwrap.shorten(clean_col_hdr, width=24, placeholder="") or clean_col_hdr[:24]
        events.append(
            f"Dialogue: 3,{_ass_time(0.0)},{_ass_time(collage_duration_sec)},CollageHdr,,0,0,0,,{{\\an5\\pos({chx},{chy})}}{_esc_ass(clean_col_hdr)}"
        )

    if glass_duration_sec > 0.0:
        hx, hy = glass_hdr_pos
        tx, ty = glass_timer_pos
        if glass_header.strip():
            clean_hdr = textwrap.shorten(glass_header.strip().upper(), width=28, placeholder="")
            if not clean_hdr:
                clean_hdr = glass_header.strip().upper()[:28]
            short_hdr = _esc_ass(clean_hdr)
            events.append(
                f"Dialogue: 3,{_ass_time(0.0)},{_ass_time(glass_duration_sec)},GlassUI,,0,0,0,,{{\\an5\\pos({hx},{hy})}}{short_hdr}"
            )
        total_i = max(1, int(round(glass_duration_sec)))
        total_lbl = _fmt_mmss(total_i)
        for sec_i in range(total_i + 1):
            t0 = float(sec_i)
            t1 = min(glass_duration_sec + 0.2, float(sec_i + 1))
            if t1 <= t0:
                continue
            cur_lbl = _fmt_mmss(min(sec_i, total_i))
            events.append(
                f"Dialogue: 3,{_ass_time(t0)},{_ass_time(t1)},GlassUI,,0,0,0,,{{\\an5\\b0\\fs25\\pos({tx},{ty})}}{cur_lbl} / {total_lbl}"
            )

    if preset.show_hook_banner and hook_text.strip():
        wrapped_lines = textwrap.wrap(hook_text.strip().upper(), width=26)[:2]
        wrapped_hook = "\\N".join(_esc_ass(line) for line in wrapped_lines)
        events.append(
            f"Dialogue: 2,{_ass_time(0.0)},{_ass_time(preset.hook_duration_sec)},Hook,,0,0,0,,{wrapped_hook}"
        )

    if words:
        grp_size = max(1, preset.words_per_caption_group)
        prev_end = 0.0
        for i in range(0, len(words), grp_size):
            group = words[i : i + grp_size]
            next_group_start = words[i + grp_size].start if (i + grp_size) < len(words) else None
            for active_idx, active_w in enumerate(group):
                w_start = max(prev_end, active_w.start)
                if active_idx + 1 < len(group):
                    w_end = max(active_w.end, group[active_idx + 1].start)
                else:
                    # Keep the last spoken phrase visible across brief speaker pauses (no blank box flash)
                    hold_cap = 1.45 if pos_y_for_time else 0.75
                    w_end = min(active_w.end + hold_cap, w_start + hold_cap + 0.8)
                    if next_group_start is not None:
                        w_end = min(w_end, max(w_start + 0.06, next_group_start - 0.01))
                if w_end <= w_start:
                    w_end = w_start + 0.08
                prev_end = w_end

                parts: list[str] = []
                for j, tok in enumerate(group):
                    raw_tok = tok.word.upper() if preset.uppercase_captions else tok.word
                    clean_tok = _esc_ass(raw_tok)
                    if j == active_idx:
                        pop = preset.active_pop_scale
                        parts.append(
                            f"{{\\b1\\c{preset.highlight_color_ass}\\fscx{pop}\\fscy{pop}}}{clean_tok}"
                            f"{{\\b{1 if preset.bold_base else 0}\\c{preset.primary_color_ass}\\fscx100\\fscy100}}"
                        )
                    else:
                        parts.append(clean_tok)
                pos_tag = f"{{\\an5\\pos({width // 2},{pos_y_for_time((w_start + w_end) / 2.0)})}}" if pos_y_for_time else ""
                events.append(
                    f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{pos_tag}{' '.join(parts)}"
                )
    elif segments:
        # Clean phrase-level fallback when only .srt timestamps are available
        for idx_s, seg in enumerate(segments):
            if seg.end <= seg.start:
                continue
            seg_end = seg.end
            if idx_s + 1 < len(segments):
                next_s = segments[idx_s + 1].start
                if pos_y_for_time and (next_s - seg.end) <= 1.45:
                    seg_end = max(seg.start + 0.1, next_s - 0.01)
                else:
                    seg_end = min(seg_end, max(seg.start + 0.1, next_s - 0.01))
            wrapped_lines = textwrap.wrap(seg.text.strip(), width=28)[:2]
            wrapped = "\\N".join(_esc_ass(line) for line in wrapped_lines)
            pos_tag = f"{{\\an5\\pos({width // 2},{pos_y_for_time((seg.start + seg_end) / 2.0)})}}" if pos_y_for_time else ""
            events.append(
                f"Dialogue: 1,{_ass_time(seg.start)},{_ass_time(seg_end)},Caption,,0,0,0,,{pos_tag}{wrapped}"
            )

    out_ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass_path
