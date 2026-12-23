"""ASS subtitle & Kinetic Typography generator supporting 8 viral caption engines."""

from __future__ import annotations

import re
import textwrap
from pathlib import Path
from typing import Callable, Optional

from src.config import EditingPreset
from src.transcriber import TranscriptSegment, WordTimestamp

PILLOW_CAPTION_STYLES = {
    "marker_lavender",
    "glide_red",
    "chip_yellow",
    "sticker",
    "comic_bubble",
    "bouncing_dot",
    "doodle_spark",
    "handwritten_wave",
    "popline",
    "typewriter",
    "highlighter_box",
    "deep_diver",
    "backdrop",
}

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "you", "your", "are", "was",
    "were", "have", "has", "had", "not", "but", "what", "when", "where", "how", "why",
    "who", "can", "will", "just", "like", "then", "than", "into", "about", "there",
    "they", "them", "their", "our", "out", "all", "one", "hai", "hain", "tha", "the",
    "aur", "par", "mein", "se", "ko", "ki", "ka", "ke", "bhi", "toh", "woh", "yeh",
    "kya", "agar", "jab", "tab", "nahi",
}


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


def _is_power_tok(word_str: str, power_set: set[str], fallback_longest: bool = False, cur_is_longest: bool = False) -> bool:
    clean = re.sub(r"[^a-zA-Z0-9%$]", "", word_str).lower()
    if not clean:
        return False
    if clean in power_set:
        return True
    if any(ch.isdigit() or ch in ("%", "$", "₹") for ch in word_str):
        return True
    if clean not in _STOPWORDS and len(clean) >= 7:
        return True
    return fallback_longest and cur_is_longest and clean not in _STOPWORDS


def _iter_word_events(
    words: list[WordTimestamp],
    grp_size: int,
    hold_cap: float,
    max_end_sec: Optional[float] = None,
):
    """Yield (group_idx, group, active_idx, w_start, w_end) with duplicate guard, pause holding, and cutoff."""
    cleaned_words: list[WordTimestamp] = []
    for w in words:
        if (
            cleaned_words
            and w.word.strip().lower() == cleaned_words[-1].word.strip().lower()
            and abs(w.start - cleaned_words[-1].start) <= 0.12
        ):
            prev = cleaned_words[-1]
            cleaned_words[-1] = WordTimestamp(word=prev.word, start=prev.start, end=max(prev.end, w.end))
            continue
        cleaned_words.append(w)

    prev_end = 0.0
    g_num = 0
    for i in range(0, len(cleaned_words), grp_size):
        group = cleaned_words[i : i + grp_size]
        next_group_start = cleaned_words[i + grp_size].start if (i + grp_size) < len(cleaned_words) else None
        for active_idx, active_w in enumerate(group):
            w_start = max(prev_end, active_w.start)
            if active_idx + 1 < len(group):
                w_end = max(active_w.end, group[active_idx + 1].start)
            else:
                w_end = min(active_w.end + hold_cap, w_start + hold_cap + 0.8)
                if next_group_start is not None:
                    w_end = min(w_end, max(w_start + 0.06, next_group_start - 0.01))
            if max_end_sec is not None:
                if w_start >= max_end_sec:
                    return
                w_end = min(w_end, max_end_sec)
            if w_end <= w_start:
                continue
            prev_end = w_end
            yield g_num, group, active_idx, w_start, w_end
        g_num += 1


def generate_ass_subtitles(
    out_ass_path: Path,
    width: int,
    height: int,
    words: list[WordTimestamp],
    segments: list[TranscriptSegment],
    hook_text: str,
    preset: EditingPreset,
    caption_style: str = "hormozi",
    alignment: int = 2,
    margin_v_override: Optional[int] = None,
    pos_y_for_time: Optional[Callable[[float], int]] = None,
    pos_x_override: Optional[int] = None,
    power_words: Optional[list[str]] = None,
    callout_pairs: Optional[list[str]] = None,
    glass_header: str = "",
    glass_duration_sec: float = 0.0,
    glass_hdr_pos: tuple[int, int] = (562, 162),
    glass_timer_pos: tuple[int, int] = (760, 1747),
    collage_header: str = "",
    collage_duration_sec: float = 0.0,
    collage_hdr_pos: tuple[int, int] = (540, 180),
    top_hook_hdr: str = "",
    top_hook_duration: float = 0.0,
    top_hook_pos: tuple[int, int] = (540, 180),
    top_hook_accent_ass: str = "&H004CC8FF&",
    callout_top_y: Optional[int] = None,
    footer_note: str = "",
    footer_duration: float = 0.0,
    footer_pos: tuple[int, int] = (540, 1760),
    outro_quote: str = "",
    outro_total_sec: float = 0.0,
    font_override: Optional[str] = None,
    font_italic: str = "auto",
    font_spacing: float = 0.0,
    custom_colors: bool = False,
) -> Path:
    scale_factor = width / 1080.0
    v_scale = height / 1920.0
    cap_font_size = max(32, int(round(preset.font_size * scale_factor)))
    box_cap_scale = 0.92 if pos_y_for_time else 1.24
    script_big_size = max(38, int(round(cap_font_size * box_cap_scale)))
    gold_big_size = max(36, int(round(cap_font_size * 0.96)))
    clean_doc_size = max(36, int(round(cap_font_size * 1.06)))
    is_dark_caption_ink = preset.primary_color_ass in ("&H00161414&", "&H001A1816&", "&H00271811&")
    clean_doc_prim = preset.primary_color_ass if is_dark_caption_ink else "&H00FFFFFF&"
    clean_doc_out_col = "&H00FFFFFF&" if is_dark_caption_ink else "&H55000000&"
    clean_doc_bord = "0" if is_dark_caption_ink else "2.5"
    clean_doc_shad = "0" if is_dark_caption_ink else "2"
    callout_size = max(48, int(round(82 * scale_factor)))
    collage_hdr_size = max(46, int(round(82 * v_scale if height >= width else 64 * scale_factor)))
    top_hook_size = max(28, int(round(42 * scale_factor)))
    base_margin = preset.caption_margin_v if margin_v_override is None else margin_v_override
    cap_margin_v = 0 if alignment == 5 else max(60, int(round(base_margin * v_scale)))
    hook_font_size = max(32, int(round(52 * scale_factor)))
    hook_margin_v = max(70, int(round(160 * v_scale)))
    bold_flag = -1 if preset.bold_base else 0
    italic_flag = -1 if font_italic == "on" else 0
    cap_font_family = font_override or preset.font_name
    clean_doc_size = max(36, int(round(cap_font_size * 1.06)))
    is_dark_caption_ink = preset.primary_color_ass in ("&H00161414&", "&H001A1816&", "&H00271811&")
    clean_doc_prim = preset.primary_color_ass if (is_dark_caption_ink or custom_colors) else "&H00FFFFFF&"
    clean_doc_out_col = preset.outline_color_ass if custom_colors else ("&H00FFFFFF&" if is_dark_caption_ink else "&H55000000&")
    clean_doc_bord = str(preset.outline_width) if preset.outline_width != 3 else ("0" if is_dark_caption_ink else "2.5")
    clean_doc_shad = str(preset.shadow_depth) if preset.shadow_depth >= 0 else ("0" if is_dark_caption_ink else "2")
    clean_doc_font = font_override or "Noto Sans"
    back_colour = "&H00000000&" if preset.outline_width == 0 and preset.shadow_depth == 0 else "&H80000000&"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,{cap_font_family},{cap_font_size},{preset.primary_color_ass},&H000000FF,{preset.outline_color_ass},{back_colour},{bold_flag},{italic_flag},0,0,100,100,{font_spacing:.1f},0,1,{preset.outline_width},{preset.shadow_depth},{alignment},70,70,{cap_margin_v},1
Style: Hook,{preset.font_name},{hook_font_size},&H00000000,&H000000FF,&H0000FFFF,&H0000FFFF,-1,0,0,0,100,100,0,0,3,18,0,8,70,70,{hook_margin_v},1
Style: GlassUI,Noto Sans,29,&H00F8F8FA&,&H000000FF,&H00000000&,&H00000000&,-1,0,0,0,100,100,1.2,0,1,0,0,5,10,10,0,1
Style: CollageHdr,DejaVu Sans,{collage_hdr_size},&H00161414&,&H000000FF,&H00E6F0F4&,&H00000000&,-1,0,0,0,86,100,2.0,0,1,0,0,5,30,30,0,1
Style: TopHookBar,Montserrat,{top_hook_size},&H00FFFFFF&,&H000000FF,&H00000000&,&H00000000&,-1,0,0,0,100,100,0.6,0,1,2,1,5,40,40,0,1
Style: WhiteStripHdr,Montserrat,{max(28, int(round(40 * scale_factor)))},&H00141416&,&H000000FF,&H00FFFFFF&,&H00000000&,-1,0,0,0,100,100,0,0,1,0,0,5,40,40,0,1
Style: FooterNote,Noto Sans,{max(20, int(round(26 * scale_factor)))},&H44FFFFFF&,&H000000FF,&H00000000&,&H00000000&,0,0,0,0,100,100,0.5,0,1,0,0,5,30,30,0,1
Style: BurgundyBox,Montserrat,{max(30, int(round(cap_font_size * 0.92)))},&H00FFFFFF&,&H000000FF,&H0014145C&,&H0014145C&,-1,0,0,0,100,100,0,0,3,14,0,5,40,40,0,1
Style: RedCallout,Montserrat,{callout_size},&H002A28E5&,&H000000FF,&H00101040&,&H00000000&,-1,0,0,0,94,100,-1.0,0,1,2,2,5,40,40,0,1
Style: CleanDoc,{clean_doc_font},{clean_doc_size},{clean_doc_prim},&H000000FF,{clean_doc_out_col},&H00000000&,{bold_flag},{italic_flag},0,0,100,100,{(-0.4 + font_spacing):.1f},0,1,{clean_doc_bord},{clean_doc_shad},5,60,60,0,1
Style: OutroQuote,Montserrat,{max(32, int(round(56 * scale_factor)))},&H00FFFFFF&,&H000000FF,&H00000000&,&H00000000&,-1,0,0,0,100,100,1.2,0,1,0,0,5,60,60,0,1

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

    if top_hook_duration > 0.0 and top_hook_hdr.strip():
        thx, thy = top_hook_pos
        dangling = {"AT", "TO", "IN", "ON", "OF", "FOR", "WITH", "BY", "FROM", "AND", "OR", "THE", "A", "AN", "AS"}
        hdr_words = top_hook_hdr.strip().upper().split()[:7]
        while len(hdr_words) > 4 and hdr_words[-1].rstrip(".,!?:;") in dangling:
            hdr_words.pop()
        mid_hi = len(hdr_words) // 2 if len(hdr_words) >= 3 else max(0, len(hdr_words) - 1)
        rendered_parts = [
            f"{{\\c{top_hook_accent_ass}}}{_esc_ass(w)}{{\\c&H00FFFFFF&}}" if i == mid_hi else _esc_ass(w)
            for i, w in enumerate(hdr_words)
        ]
        if len(" ".join(hdr_words)) > 26 and len(rendered_parts) >= 4:
            br = len(rendered_parts) // 2
            rendered_hdr = f"{' '.join(rendered_parts[:br])}\\N{' '.join(rendered_parts[br:])}"
        else:
            rendered_hdr = " ".join(rendered_parts)
        events.append(
            f"Dialogue: 3,{_ass_time(0.0)},{_ass_time(top_hook_duration)},TopHookBar,,0,0,0,,{{\\an5\\pos({thx},{thy})}}{rendered_hdr}"
        )

    if footer_duration > 0.0 and footer_note.strip():
        fx, fy = footer_pos
        events.append(
            f"Dialogue: 3,{_ass_time(0.0)},{_ass_time(footer_duration)},FooterNote,,0,0,0,,{{\\an5\\pos({fx},{fy})}}{_esc_ass(footer_note.strip())}"
        )

    has_outro = outro_total_sec > 2.2 and bool(outro_quote.strip())
    cap_end_cutoff = (outro_total_sec - 0.92) if has_outro else None
    if has_outro:
        q_txt = _esc_ass(textwrap.shorten(outro_quote.strip().upper(), width=38, placeholder=""))
        t0 = max(0.0, outro_total_sec - 0.85)
        events.append(
            f"Dialogue: 4,{_ass_time(t0)},{_ass_time(outro_total_sec)},OutroQuote,,0,0,0,,{{\\an5\\pos({width // 2},{height // 2})\\fad(180,100)}}{q_txt}"
        )

    if glass_duration_sec > 0.0:
        hx, hy = glass_hdr_pos
        tx, ty = glass_timer_pos
        if glass_header.strip():
            clean_hdr = textwrap.shorten(glass_header.strip().upper(), width=28, placeholder="") or glass_header.strip().upper()[:28]
            events.append(
                f"Dialogue: 3,{_ass_time(0.0)},{_ass_time(glass_duration_sec)},GlassUI,,0,0,0,,{{\\an5\\pos({hx},{hy})}}{_esc_ass(clean_hdr)}"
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

    power_set = {re.sub(r"[^a-zA-Z0-9%$]", "", pw).lower() for pw in (power_words or []) if pw.strip()}
    cx_default = pos_x_override if pos_x_override is not None else (width // 2)
    cy_default = (height // 2) if alignment == 5 else int(height * 0.72)
    hold_cap = 1.45 if pos_y_for_time else 0.85

    def _xy(t_mid: float) -> tuple[int, int]:
        y_val = pos_y_for_time(t_mid) if pos_y_for_time else cy_default
        return cx_default, y_val

    if caption_style == "off" or caption_style in PILLOW_CAPTION_STYLES:
        out_ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
        return out_ass_path

    if words:
        grp_size = max(1, preset.words_per_caption_group)
        if caption_style in ("red_script", "gold_italic", "gold_tier"):
            grp_size = 3
        elif caption_style == "clean_doc":
            grp_size = 3

        is_dark_ink = preset.primary_color_ass in ("&H00161414&", "&H001A1816&", "&H00271811&")
        base_ink_col = preset.primary_color_ass if is_dark_ink else "&H00FFFFFF&"
        base_bord = 0 if is_dark_ink else preset.outline_width

        # 1. Neon Green Glow / Gold 2-Tier / Red Script & Gold Italic Kinetic / Red Callout / Burgundy Box / Clean Doc / Hormozi
        if caption_style == "neon_green":
            glow_ass = preset.highlight_color_ass if custom_colors else "&H0055FF33&"
            base_c = preset.primary_color_ass if custom_colors else "&H00FFFFFF&"
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, grp_size, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                fg_parts, gl_parts = [], []
                for j, tok in enumerate(group):
                    w_txt = _esc_ass(tok.word.upper())
                    if j == active_idx:
                        fg_parts.append(f"{{\\b1\\c{glow_ass}\\fscx108\\fscy108}}{w_txt}{{\\c{base_c}\\fscx100\\fscy100}}")
                    else:
                        fg_parts.append(w_txt)
                    gl_parts.append(w_txt)
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c{glow_ass}\\3c{glow_ass}\\bord6\\blur8\\shad0\\alpha&H68&}}{' '.join(gl_parts)}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c{base_c}\\bord0\\shad0}}{' '.join(fg_parts)}")

        elif caption_style == "gold_tier":
            gold_ass = "&H0048C8FF&" if not is_dark_ink else "&H002458C8&"
            gold_glow = "&H002090D8&"
            top_tier_fs = max(24, int(cap_font_size * 0.56))
            lx = int(round(width * 0.14)) if pos_x_override is None else max(40, pos_x_override - int(width * 0.25))
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, grp_size, hold_cap, cap_end_cutoff):
                _, y = _xy((w_start + w_end) / 2.0)
                split_pt = 1 if len(group) >= 2 else len(group)
                top_toks = group[:split_pt]
                bot_toks = group[split_pt:]
                if not bot_toks:
                    top_toks, bot_toks = [], top_toks
                top_str = " ".join(
                    f"{{\\alpha&H00&\\c{base_ink_col}}}{_esc_ass(t.word.upper())}"
                    if i <= active_idx
                    else f"{{\\alpha&H65&\\c{base_ink_col}}}{_esc_ass(t.word.upper())}"
                    for i, t in enumerate(top_toks)
                )
                bot_fg = " ".join(
                    f"{{\\alpha&H00&\\c{gold_ass}}}{_esc_ass(t.word.upper())}"
                    if (len(top_toks) + i) <= active_idx
                    else f"{{\\alpha&H75&\\c{gold_ass}}}{_esc_ass(t.word.upper())}"
                    for i, t in enumerate(bot_toks)
                )
                bot_plain = " ".join(_esc_ass(t.word.upper()) for t in bot_toks)
                y_top = y - 8   # \an1 grows UPWARD -> guaranteed zero collision
                y_bot = y + 4   # \an7 grows DOWNWARD
                if not is_dark_ink:
                    events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an7\\pos({lx},{y_bot})\\fs{gold_big_size}\\c{gold_glow}\\3c{gold_glow}\\bord5\\blur8\\shad0\\alpha&H75&}}{bot_plain}")
                if top_str:
                    events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an1\\pos({lx},{y_top})\\fs{top_tier_fs}\\bord0\\shad0}}{top_str}")
                events.append(f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an7\\pos({lx},{y_bot})\\fs{gold_big_size}\\bord0\\shad1}}{bot_fg}")

        elif caption_style in ("red_script", "gold_italic"):
            is_red = caption_style == "red_script"
            hero_font = font_override or ("Dancing Script" if is_red else "Playfair Display")
            hero_italic = "\\i0" if font_italic == "off" else ("\\i1" if (font_italic == "on" or not is_red) else "")
            if custom_colors:
                hero_col = preset.highlight_color_ass
                glow_col = hero_col
            elif is_dark_ink:
                # High-contrast Crimson or Electric Purple when sitting inside bright/yellow boxes
                hero_col = "&H00261CD4&" if is_red else preset.highlight_color_ass
                glow_col = hero_col
            else:
                hero_col = "&H00322EE8&" if is_red else "&H0048C8FF&"
                glow_col = "&H002018B8&" if is_red else "&H001888D0&"
            base_fs = max(28, int(round(cap_font_size * (0.78 if pos_y_for_time else 0.92))))
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, grp_size, hold_cap, cap_end_cutoff):
                _, y = _xy((w_start + w_end) / 2.0)
                shift_x = 0 if (pos_x_override is not None or pos_y_for_time is not None) else (-int(width * 0.06) if g_num % 3 == 1 else (int(width * 0.06) if g_num % 3 == 2 else 0))
                kx = cx_default + shift_x
                longest_len = max((len(t.word) for t in group), default=0)
                lines_out: list[str] = []
                visible = group[: active_idx + 1]
                for idx_v, tok in enumerate(visible):
                    is_pw = _is_power_tok(tok.word, power_set, True, len(tok.word) == longest_len)
                    clean_w = _esc_ass(tok.word.lower() if (is_pw and is_red) else (tok.word.upper() if is_pw else tok.word))
                    pop_tag = "\\fscx120\\fscy120\\t(0,110,\\fscx100\\fscy100)" if idx_v == active_idx else ""
                    if is_pw:
                        pw_bord = 0 if is_dark_ink else 1
                        pw_blur = 0 if is_dark_ink else 2
                        pw_shad = 0 if is_dark_ink else 2
                        lines_out.append(
                            f"{{\\fn{hero_font}{hero_italic}\\b1\\fs{script_big_size}\\c{hero_col}\\3c{glow_col}\\bord{pw_bord}\\blur{pw_blur}\\shad{pw_shad}{pop_tag}}}{clean_w}"
                            f"{{\\fn{cap_font_family}\\i{1 if font_italic == 'on' else 0}\\fs{base_fs}\\c{base_ink_col}\\bord{base_bord}\\blur0\\shad0}}"
                        )
                    else:
                        lines_out.append(f"{{\\b1\\fs{base_fs}\\c{base_ink_col}\\bord{base_bord}\\shad0{pop_tag}}}{clean_w}")
                txt_ass = " ".join(lines_out)
                events.append(
                    f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({kx},{y})\\fad(40,20)}}{txt_ass}"
                )

        elif caption_style == "red_callout":
            # Simultaneous Big Red Top Callout (strictly matching spoken phrase) + Crisp White Micro Captions
            cy_chest = int(height * 0.74) if not pos_y_for_time else pos_y_for_time(0.0)
            cy_top = callout_top_y if callout_top_y is not None else int(height * 0.19)
            last_call_txt = ""
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                if cap_end_cutoff is not None and w_start >= cap_end_cutoff:
                    continue
                end_cap = min(w_end, cap_end_cutoff) if cap_end_cutoff is not None else w_end
                if end_cap <= w_start:
                    continue
                if active_idx == 0:
                    g_end = min(group[-1].end + 0.45, words[min(len(words) - 1, (g_num + 1) * 3)].start if (g_num + 1) * 3 < len(words) else group[-1].end + 0.5)
                    if cap_end_cutoff is not None:
                        g_end = min(g_end, cap_end_cutoff)
                    phrase_txt = " ".join(t.word for t in group)
                    num_m = re.search(r"\b(?:not\s+)?\d+\s*\w*", phrase_txt, re.I)
                    if num_m:
                        call_txt = num_m.group(0).upper()
                    else:
                        pw_hits = [re.sub(r"[^a-zA-Z0-9]", "", t.word).upper() for t in group if _is_power_tok(t.word, power_set)]
                        if pw_hits:
                            call_txt = " ".join(pw_hits[:2])
                        else:
                            longest = max((re.sub(r"[^a-zA-Z0-9]", "", t.word).upper() for t in group), key=len, default="")
                            call_txt = longest if len(longest) >= 5 else ""
                    if call_txt and call_txt != last_call_txt and g_end > w_start:
                        last_call_txt = call_txt
                        events.append(
                            f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(max(end_cap, g_end))},RedCallout,,0,0,0,,{{\\an5\\pos({cx_default},{cy_top})\\fscx124\\fscy124\\t(0,110,\\fscx100\\fscy100)}}{_esc_ass(call_txt)}"
                        )
                micro = " ".join(
                    f"{{\\c&H00FFFFFF&\\b1}}{_esc_ass(t.word.upper())}" if j == active_idx else f"{{\\c&H00B8B8BE&\\b1}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(
                    f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(end_cap)},Caption,,0,0,0,,{{\\an5\\pos({cx_default},{cy_chest})\\fs{max(28, int(cap_font_size * 0.72))}\\bord2\\shad1}}{micro}"
                )

        elif caption_style == "burgundy_box":
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                longest_len = max((len(t.word) for t in group), default=0)
                plain_w = [t.word for i, t in enumerate(group) if not _is_power_tok(t.word, power_set, True, len(t.word) == longest_len)]
                box_w = [t.word.upper() for i, t in enumerate(group) if _is_power_tok(t.word, power_set, True, len(t.word) == longest_len)]
                if plain_w:
                    events.append(
                        f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y - int(cap_font_size * 0.52)})\\c{preset.primary_color_ass}\\bord0\\shad0}}{_esc_ass(' '.join(plain_w))}"
                    )
                if box_w:
                    events.append(
                        f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(w_end)},BurgundyBox,,0,0,0,,{{\\an5\\pos({x},{y + int(cap_font_size * 0.45)})}}{_esc_ass(' '.join(box_w))}"
                    )

        elif caption_style == "clean_doc":
            # Build strictly non-overlapping group intervals from monotonic _iter_word_events
            clean_groups: dict[int, list] = {}
            for g_idx, group, _, w_start, w_end in _iter_word_events(words, grp_size, hold_cap, cap_end_cutoff):
                if g_idx not in clean_groups:
                    clean_groups[g_idx] = [group, w_start, w_end]
                else:
                    clean_groups[g_idx][2] = max(clean_groups[g_idx][2], w_end)
            for group, g_start, g_end in clean_groups.values():
                if g_end <= g_start:
                    continue
                x, y = _xy((g_start + g_end) / 2.0)
                phrase = " ".join(_esc_ass(t.word) for t in group)
                events.append(
                    f"Dialogue: 1,{_ass_time(g_start)},{_ass_time(g_end)},CleanDoc,,0,0,0,,{{\\an5\\pos({x},{y})\\fad(65,45)}}{phrase}"
                )

        elif caption_style == "decode":
            scramble_pool = ("1&VA", "@X4#", "#Q9$", "Z0@!", "M7*?")
            dec_fs = max(34, int(round(cap_font_size * 0.96)))
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                dur = w_end - w_start
                t1 = min(w_end, w_start + min(0.055, dur * 0.28))
                t2 = min(w_end, t1 + min(0.055, dur * 0.28))
                vis = group[: active_idx + 1]
                cur_w = group[active_idx].word.upper()
                raw_scram = scramble_pool[(g_num + active_idx) % len(scramble_pool)]
                s1 = (raw_scram * 3)[: max(2, len(cur_w))]
                s2 = (cur_w[: max(1, len(cur_w) // 2)] + raw_scram)[: max(2, len(cur_w))]

                def _fmt_decode(toks_pre: list[str], tail_ass: str) -> str:
                    all_toks = toks_pre + [tail_ass]
                    if len(all_toks) >= 3:
                        return f"{' '.join(all_toks[:2])}\\N{all_toks[2]}"
                    return " ".join(all_toks)

                pre = [_esc_ass(t.word.upper()) for t in vis[:-1]]
                dec_fn = font_override or "Courier Prime"
                base_dec = f"\\fn{dec_fn}\\b{1 if preset.bold_base else 0}\\i{1 if font_italic == 'on' else 0}\\fs{dec_fs}\\an5\\pos({x},{y})\\c{preset.primary_color_ass if custom_colors else '&H00FFFFFF&'}\\3c{preset.outline_color_ass}\\bord{preset.outline_width}\\shad{preset.shadow_depth}"
                if t1 > w_start + 0.01:
                    msg1 = _fmt_decode(pre, f"{{\\c&H0078EE5A&}}{_esc_ass(s1)}{{\\c&H00FFFFFF&}}")
                    events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(t1)},Caption,,0,0,0,,{{{base_dec}}}{msg1}")
                if t2 > t1 + 0.01:
                    msg2 = _fmt_decode(pre, f"{{\\c&H0098FF82&}}{_esc_ass(s2)}{{\\c&H00FFFFFF&}}")
                    events.append(f"Dialogue: 1,{_ass_time(t1)},{_ass_time(t2)},Caption,,0,0,0,,{{{base_dec}}}{msg2}")
                msg_fin = _fmt_decode(pre, _esc_ass(cur_w))
                events.append(f"Dialogue: 1,{_ass_time(t2)},{_ass_time(w_end)},Caption,,0,0,0,,{{{base_dec}}}{msg_fin}")

        elif caption_style == "font_shuffle":
            cond_fs = max(42, int(round(cap_font_size * 1.18)))
            scr_fs = max(44, int(round(cap_font_size * 1.24)))
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                split_pt = max(1, len(group) - 1) if len(group) >= 2 else len(group)
                top_toks = group[:split_pt]
                bot_toks = group[split_pt:]
                top_s = " ".join(
                    f"{{\\alpha&H00&}}{_esc_ass(t.word.upper())}" if j <= active_idx else f"{{\\alpha&H70&}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(top_toks)
                )
                bot_s = " ".join(
                    f"{{\\alpha&H00&}}{_esc_ass(t.word.lower())}" if (split_pt + j) <= active_idx else f"{{\\alpha&H80&}}{_esc_ass(t.word.lower())}"
                    for j, t in enumerate(bot_toks)
                )
                if top_s:
                    events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\fn{font_override or 'Bebas Neue'}\\b1\\fs{cond_fs}\\an5\\pos({x},{y - 26})\\c&H00FFFFFF&\\bord3\\shad2}}{top_s}")
                if bot_s:
                    events.append(f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\fn{font_override or 'Dancing Script'}\\b1\\fs{scr_fs}\\an5\\pos({x},{y + 30})\\c&H00FFFFFF&\\bord2\\shad2}}{bot_s}")

        elif caption_style == "breathe":
            br_fs = max(38, int(round(cap_font_size * 1.06)))
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                ang = 4.0 if g_num % 2 == 0 else -4.0
                row = " ".join(
                    f"{{\\c&H0048FF55&}}{_esc_ass(t.word.upper())}" if j == active_idx else f"{{\\c&H00FFFFFF&}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\fs{br_fs}\\frz{ang}\\3c&H00E838A8&\\bord8\\blur4\\shad0\\alpha&H40&}}{row}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\fs{br_fs}\\frz{ang}\\3c&H00D82898&\\bord4\\shad0\\fscx110\\fscy110\\t(0,110,\\fscx100\\fscy100)}}{row}")

        elif caption_style == "stack_cut":
            stk_fs = max(38, int(round(cap_font_size * 1.02)))
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                stacked = "\\N".join(
                    f"{{\\c&H00FFFFFF&\\fscx108\\fscy108}}{_esc_ass(t.word.upper())}{{\\fscx100\\fscy100}}"
                    if j == active_idx
                    else f"{{\\c&H00C6D0FF&}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\fs{stk_fs}\\fsp1\\bord2\\shad2\\blur0.8}}{stacked}")

        elif caption_style == "pod_magenta":
            pm_fs = max(46, int(round(cap_font_size * 1.28)))
            pm_hl = preset.highlight_color_ass if custom_colors else "&H00F848FF&"
            pm_base = preset.primary_color_ass if custom_colors else "&H00D028D8&"
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 2, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                row = " ".join(
                    f"{{\\c{pm_hl}\\fscx112\\fscy112}}{_esc_ass(t.word.upper())}{{\\fscx100\\fscy100}}"
                    if j == active_idx
                    else f"{{\\c{pm_base}}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\fn{font_override or 'Bebas Neue'}\\b1\\an5\\pos({x},{y})\\fs{pm_fs}\\3c{preset.outline_color_ass}\\bord{max(2, preset.outline_width)}\\shad2}}{row}")

        elif caption_style == "crossline":
            cl_fs = max(30, int(round(cap_font_size * 0.78)))
            shift_px = max(36, int(round(width * 0.08)))
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 4, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                mid = max(1, len(group) // 2)
                top_toks, bot_toks = group[:mid], group[mid:]
                top_s = " ".join(f"{{\\alpha&H00&}}{_esc_ass(t.word.lower())}" if j <= active_idx else f"{{\\alpha&H65&}}{_esc_ass(t.word.lower())}" for j, t in enumerate(top_toks))
                bot_s = " ".join(f"{{\\alpha&H00&}}{_esc_ass(t.word.lower())}" if (mid + j) <= active_idx else f"{{\\alpha&H65&}}{_esc_ass(t.word.lower())}" for j, t in enumerate(bot_toks))
                if top_s:
                    events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x - shift_px},{y - 24})\\fs{cl_fs}\\c&H00FFFFFF&\\bord1\\shad2}}{top_s}")
                if bot_s:
                    events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x + shift_px},{y + 24})\\fs{cl_fs}\\c&H00FFFFFF&\\bord1\\shad2}}{bot_s}")

        elif caption_style == "baby_steps":
            pink_ass = "&H00B455FF&"
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                vis = " ".join(_esc_ass(t.word.upper()) for t in group[: active_idx + 1])
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c{pink_ass}\\3c{pink_ass}\\bord6\\blur8\\shad0\\alpha&H55&}}{vis}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c&H00FFFFFF&\\3c{pink_ass}\\bord2\\shad0\\fscx108\\fscy108\\t(0,95,\\fscx100\\fscy100)}}{vis}")

        elif caption_style == "youshaei":
            mint_ass = "&H00D4F545&"
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 4, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                row = " ".join(
                    f"{{\\alpha&H00&\\c{mint_ass}\\b1}}{_esc_ass(t.word.upper())}"
                    if j == active_idx
                    else f"{{\\alpha&H78&\\c&H00D8D8DC&\\b1}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\fs{max(28, int(cap_font_size * 0.78))}\\bord0\\shad0}}{row}")

        elif caption_style == "glitch_3d":
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                txt = " ".join(_esc_ass(t.word.lower() if j != active_idx else t.word.upper()) for j, t in enumerate(group))
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x - 5},{y + 4})\\c&H002222EE&\\bord0\\shad0\\alpha&H35&}}{txt}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x + 4},{y - 2})\\c&H00F0D820&\\bord0\\shad0\\alpha&H45&}}{txt}")
                events.append(f"Dialogue: 2,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c&H0038B8FF&\\bord1\\shad0}}{txt}")

        elif caption_style == "retro_3d":
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                txt = " ".join(_esc_ass(t.word.upper()) for t in group)
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x + 5},{y + 6})\\c&H00181898&\\3c&H00181898&\\bord4\\shad0}}{txt}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\c&H0030C8FF&\\3c&H001848C8&\\bord3\\shad0\\fscx108\\fscy108\\t(0,90,\\fscx100\\fscy100)}}{txt}")

        elif caption_style == "beasty":
            hl_b = preset.highlight_color_ass if custom_colors else "&H0044FF55&"
            base_b = preset.primary_color_ass if custom_colors else "&H00FFFFFF&"
            out_b = preset.outline_color_ass
            for g_num, group, active_idx, w_start, w_end in _iter_word_events(words, 2, hold_cap, cap_end_cutoff):
                x, y = _xy((w_start + w_end) / 2.0)
                ang = 2.5 if g_num % 2 == 0 else -2.5
                txt = " ".join(
                    f"{{\\c{hl_b}}}{_esc_ass(t.word.upper())}" if j == active_idx else f"{{\\c{base_b}}}{_esc_ass(t.word.upper())}"
                    for j, t in enumerate(group)
                )
                events.append(f"Dialogue: 0,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\frz{ang}\\bord7\\blur5\\3c{out_b}\\shad0}}{txt}")
                events.append(f"Dialogue: 1,{_ass_time(w_start)},{_ass_time(w_end)},Caption,,0,0,0,,{{\\an5\\pos({x},{y})\\frz{ang}\\bord{max(1, min(6, preset.outline_width))}\\3c{out_b}\\shad0\\fscx118\\fscy118\\t(0,100,\\fscx100\\fscy100)}}{txt}")

        else:  # "hormozi" & card defaults
            for _, group, active_idx, w_start, w_end in _iter_word_events(words, grp_size, hold_cap, cap_end_cutoff):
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
                pos_tag = f"{{\\an5\\pos({cx_default},{pos_y_for_time((w_start + w_end) / 2.0)})}}" if pos_y_for_time else ""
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
            x, y = _xy((seg.start + seg_end) / 2.0)
            pos_tag = f"{{\\an5\\pos({x},{y})}}" if (pos_y_for_time or pos_x_override is not None) else ""
            events.append(
                f"Dialogue: 1,{_ass_time(seg.start)},{_ass_time(seg_end)},Caption,,0,0,0,,{pos_tag}{wrapped}"
            )

    out_ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_ass_path
