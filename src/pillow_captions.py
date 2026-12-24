"""Pillow RGBA pixel-exact caption renderer (tilted markers, chips, bubbles, bouncing dot, doodles, typewriter)."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path
from typing import Callable, Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.captions import _iter_word_events
from src.transcriber import TranscriptSegment, WordTimestamp

PILLOW_STYLES = {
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


def _load_font(
    assets_dir: Optional[Path],
    names: tuple[str, ...],
    size: int,
    font_bold: str = "auto",
) -> ImageFont.FreeTypeFont:
    paths: list[Path] = []
    if assets_dir:
        for n in names:
            paths.append(assets_dir / "fonts" / n)
    paths.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
            Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
            Path("/System/Library/Fonts/Helvetica.ttc"),
        ]
    )
    target_w = 400 if font_bold == "off" else 750
    for p in paths:
        if p.exists():
            try:
                ft = ImageFont.truetype(str(p), size)
                try:
                    axes = ft.get_variation_axes()
                    if axes:
                        vals = [target_w if ax.get("tag") == b"wght" or ax.get("name") == b"Weight" else ax.get("default", 0) for ax in axes]
                        ft.set_variation_by_axes(vals)
                except Exception:
                    pass
                return ft
            except OSError:
                continue
    return ImageFont.load_default()


def _text_size(draw: ImageDraw.ImageDraw, txt: str, font: ImageFont.ImageFont) -> tuple[int, int]:
    bbox = draw.textbbox((0, 0), txt, font=font)
    return max(1, bbox[2] - bbox[0]), max(1, bbox[3] - bbox[1])


def _draw_rotated_pill(
    canvas: Image.Image,
    cx: float,
    cy: float,
    w: int,
    h: int,
    fill_rgba: tuple[int, int, int, int],
    angle_deg: float,
    radius: int = 8,
    outline_rgba: Optional[tuple[int, int, int, int]] = None,
    outline_w: int = 0,
) -> None:
    pad = 12
    tmp = Image.new("RGBA", (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
    td = ImageDraw.Draw(tmp)
    td.rounded_rectangle(
        [pad, pad, pad + w, pad + h],
        radius=radius,
        fill=fill_rgba,
        outline=outline_rgba,
        width=outline_w,
    )
    if abs(angle_deg) > 0.1:
        tmp = tmp.rotate(angle_deg, resample=Image.BICUBIC, expand=True)
    canvas.alpha_composite(tmp, (int(round(cx - tmp.width / 2)), int(round(cy - tmp.height / 2))))


def _render_ribbon_image(
    width: int,
    strip_h: int,
    tokens: list[str],
    active_idx: int,
    style: str,
    assets_dir: Optional[Path],
    cx_center: int,
    size_scale: float = 1.0,
    custom_font_file: Optional[str] = None,
    font_bold: str = "auto",
    text_rgb: Optional[tuple[int, int, int]] = None,
    hl_rgb: Optional[tuple[int, int, int]] = None,
    outline_w: int = -1,
    outline_rgb: Optional[tuple[int, int, int]] = None,
) -> Image.Image:
    """Render one transparent RGBA caption strip centered horizontally at cx_center."""
    img = Image.new("RGBA", (width, strip_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    sf = (width / 1080.0) * max(0.70, min(1.35, size_scale))
    cy = strip_h // 2

    if style == "marker_lavender":
        font_names, base_px = ("BebasNeue.ttf", "Montserrat.ttf"), max(40, int(round(82 * sf)))
        disp = [t.upper() for t in tokens[: active_idx + 1]]
    elif style == "handwritten_wave":
        font_names, base_px = ("DancingScript.ttf", "PlayfairDisplay-Italic.ttf"), max(38, int(round(68 * sf)))
        disp = list(tokens)
    elif style == "doodle_spark":
        font_names, base_px = ("PlayfairDisplay-Italic.ttf", "Montserrat.ttf"), max(36, int(round(62 * sf)))
        disp = list(tokens)
    elif style == "typewriter":
        font_names, base_px = ("CourierPrime-Bold.ttf", "JetBrainsMono.ttf", "Montserrat.ttf"), max(30, int(round(48 * sf)))
        disp = list(tokens[: active_idx + 1])
    elif style == "backdrop":
        font_names, base_px = ("PlayfairDisplay-BoldItalic.ttf", "PlayfairDisplay-Italic.ttf", "Montserrat.ttf"), max(38, int(round(62 * sf)))
        disp = list(tokens)
    elif style == "comic_bubble":
        font_names, base_px = ("Montserrat.ttf", "BebasNeue.ttf"), max(32, int(round(52 * sf)))
        disp = [t.upper() for t in tokens]
    else:
        font_names, base_px = ("Montserrat.ttf", "BebasNeue.ttf"), max(34, int(round(58 * sf)))
        disp = [t.upper() if style in ("bouncing_dot", "popline") else t for t in tokens]

    if custom_font_file:
        font_names = (custom_font_file,) + font_names

    font = _load_font(assets_dir, font_names, base_px, font_bold=font_bold)
    space_w = max(12, int(round(18 * sf)))
    extra_pad_gap = int(round(36 * sf)) if style in ("chip_yellow", "sticker", "highlighter_box") else 0
    dims = [_text_size(draw, w_txt, font) for w_txt in disp]
    total_w = sum(w for w, _ in dims) + (space_w + extra_pad_gap) * max(0, len(disp) - 1)
    max_allowed_w = max(240, width - 96)
    if total_w > max_allowed_w:
        fit_px = max(22, int(base_px * (max_allowed_w / total_w)))
        font = _load_font(assets_dir, font_names, fit_px, font_bold=font_bold)
        dims = [_text_size(draw, w_txt, font) for w_txt in disp]
        total_w = sum(w for w, _ in dims) + (space_w + extra_pad_gap) * max(0, len(disp) - 1)
    max_h = max((h for _, h in dims), default=40)

    stroke_w = max(0, int(round(outline_w * sf))) if outline_w >= 0 else max(2, int(round(3.0 * sf)))
    stroke_rgba = (*outline_rgb, 255) if outline_rgb else (0, 0, 0, 220)
    t_rgba = (*text_rgb, 255) if text_rgb else None
    h_rgba = (*hl_rgb, 255) if hl_rgb else None

    def _dtxt(px: float, py: float, txt: str, fill_c: tuple[int, int, int, int]) -> None:
        is_dark_ink = (fill_c[0] + fill_c[1] + fill_c[2]) < 180
        use_sw = 0 if (is_dark_ink and outline_w < 0) else stroke_w
        if not is_dark_ink:
            draw.text((px + max(2, int(round(3 * sf))), py + max(3, int(round(4 * sf)))), txt, font=font, fill=(0, 0, 0, 175), anchor="mm")
        if use_sw > 0:
            draw.text((px, py), txt, font=font, fill=fill_c, anchor="mm", stroke_width=use_sw, stroke_fill=stroke_rgba)
        else:
            draw.text((px, py), txt, font=font, fill=fill_c, anchor="mm")

    # Comic speech bubble or strip bands wrap around the whole phrase
    if style == "comic_bubble":
        bw = min(width - 80, total_w + int(round(80 * sf)))
        bh = max_h + int(round(62 * sf))
        bx0 = cx_center - bw // 2
        by0 = cy - bh // 2 - 4
        draw.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=int(round(28 * sf)), fill=(255, 255, 255, 255), outline=(18, 18, 22, 255), width=max(4, int(round(5 * sf))))
        # Little triangle tail on bottom-left
        tx = bx0 + int(bw * 0.25)
        draw.polygon([(tx, by0 + bh - 2), (tx - 16, by0 + bh + 18), (tx + 22, by0 + bh - 2)], fill=(255, 255, 255, 255))
        draw.line([(tx, by0 + bh), (tx - 16, by0 + bh + 18), (tx + 22, by0 + bh)], fill=(18, 18, 22, 255), width=max(3, int(round(4 * sf))))
    elif style == "deep_diver":
        bw = min(width - 64, total_w + int(round(84 * sf)))
        bh = max_h + int(round(48 * sf))
        bx0 = cx_center - bw // 2
        by0 = cy - bh // 2
        draw.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=int(round(12 * sf)), fill=(224, 224, 230, 245))
    elif style == "backdrop":
        bh = max_h + int(round(54 * sf))
        by0 = cy - bh // 2
        draw.rectangle([0, by0, width, by0 + bh], fill=(18, 18, 24, 200))

    start_x = cx_center - total_w // 2
    cursor_x = start_x
    # Clamp slightly if ultra-long words exceed canvas
    if start_x < 28:
        cursor_x = 28

    for idx_w, (w_txt, (tw, th)) in enumerate(zip(disp, dims)):
        w_cx = cursor_x + tw / 2.0
        is_act = idx_w == active_idx
        pad_x = max(12, int(round(16 * sf)))
        pad_y = max(8, int(round(11 * sf)))

        if style == "marker_lavender":
            if is_act:
                _draw_rotated_pill(img, w_cx, cy, tw + 2 * pad_x, th + 2 * pad_y, h_rgba or (184, 150, 255, 255), angle_deg=2.6, radius=6)
                _dtxt(w_cx, cy, w_txt, (16, 16, 20, 255))
            else:
                draw.text((w_cx + 2, cy + 2), w_txt, font=font, fill=(0, 0, 0, 140), anchor="mm")
                _dtxt(w_cx, cy, w_txt, t_rgba or (255, 255, 255, 255))

        elif style == "glide_red":
            if is_act:
                _draw_rotated_pill(img, w_cx, cy, tw + 2 * pad_x, th + 2 * pad_y, h_rgba or (235, 58, 46, 255), angle_deg=0.0, radius=14)
            else:
                draw.text((w_cx + 2, cy + 2), w_txt, font=font, fill=(0, 0, 0, 175), anchor="mm")
            _dtxt(w_cx, cy, w_txt, t_rgba or (255, 255, 255, 255))

        elif style == "chip_yellow":
            bg_c = (h_rgba or (253, 224, 71, 255)) if is_act else (255, 255, 255, 255)
            _draw_rotated_pill(img, w_cx, cy, tw + 2 * pad_x, th + 2 * pad_y, bg_c, angle_deg=0.0, radius=16)
            _dtxt(w_cx, cy, w_txt, (18, 18, 22, 255))

        elif style == "sticker":
            ang = 2.4 if idx_w % 2 == 0 else -2.2
            _draw_rotated_pill(img, w_cx + 3, cy + 4, tw + 2 * pad_x, th + 2 * pad_y, (0, 0, 0, 95), angle_deg=ang, radius=10)
            _draw_rotated_pill(img, w_cx, cy, tw + 2 * pad_x, th + 2 * pad_y, (255, 255, 255, 255), angle_deg=ang, radius=10)
            col = (h_rgba or (249, 115, 22, 255)) if is_act else (20, 20, 24, 255)
            _dtxt(w_cx, cy, w_txt, col)

        elif style == "comic_bubble":
            col = (h_rgba or (225, 38, 38, 255)) if is_act else (18, 18, 22, 255)
            _dtxt(w_cx, cy - 2, w_txt, col)

        elif style == "bouncing_dot":
            draw.text((w_cx + 2, cy + 8), w_txt, font=font, fill=(0, 0, 0, 175), anchor="mm")
            _dtxt(w_cx, cy + 6, w_txt, t_rgba or (255, 255, 255, 255))
            if is_act:
                dot_r = max(8, int(round(11 * sf)))
                dot_y = cy - th // 2 - int(round(14 * sf))
                draw.ellipse([w_cx - dot_r, dot_y - dot_r, w_cx + dot_r, dot_y + dot_r], fill=h_rgba or (250, 204, 21, 255), outline=(120, 80, 0, 200), width=2)

        elif style == "doodle_spark":
            col = (h_rgba or (250, 204, 21, 255)) if is_act else (t_rgba or (255, 255, 255, 255))
            draw.text((w_cx + 2, cy + 2), w_txt, font=font, fill=(0, 0, 0, 170), anchor="mm")
            _dtxt(w_cx, cy, w_txt, col)
            if is_act:
                sx, sy = cursor_x + tw + 4, cy - th // 2
                for deg in (-65, -35, -5, 25):
                    rad = math.radians(deg)
                    p0 = (sx + math.cos(rad) * 6, sy + math.sin(rad) * 6)
                    p1 = (sx + math.cos(rad) * 20, sy + math.sin(rad) * 20)
                    draw.line([p0, p1], fill=h_rgba or (250, 204, 21, 255), width=max(3, int(round(4 * sf))))

        elif style == "handwritten_wave":
            draw.text((w_cx + 2, cy - 2), w_txt, font=font, fill=(0, 0, 0, 165), anchor="mm")
            _dtxt(w_cx, cy - 4, w_txt, t_rgba or (255, 255, 255, 255))
            if is_act:
                uy = cy + th // 2 + 6
                wave_pts = [
                    (wx, uy + int(round(4 * math.sin((wx - cursor_x) * 0.25))))
                    for wx in range(int(cursor_x), int(cursor_x + tw), 3)
                ]
                if len(wave_pts) >= 2:
                    draw.line(wave_pts, fill=h_rgba or (250, 204, 21, 255), width=max(4, int(round(5 * sf))))

        elif style == "popline":
            draw.text((w_cx + 2, cy - 2), w_txt, font=font, fill=(0, 0, 0, 175), anchor="mm")
            _dtxt(w_cx, cy - 4, w_txt, t_rgba or (255, 255, 255, 255))
            if is_act:
                uy = cy + th // 2 + 4
                draw.rounded_rectangle([cursor_x - 4, uy, cursor_x + tw + 4, uy + max(6, int(round(8 * sf)))], radius=4, fill=h_rgba or (168, 85, 247, 255))

        elif style == "typewriter":
            draw.text((w_cx + 2, cy + 2), w_txt, font=font, fill=(0, 0, 0, 180), anchor="mm")
            _dtxt(w_cx, cy, w_txt, t_rgba or (255, 255, 255, 255))
            if is_act:
                cx_cur = cursor_x + tw + 8
                ch = max(24, int(round(th * 1.15)))
                draw.rectangle([cx_cur, cy - ch // 2, cx_cur + max(10, int(round(14 * sf))), cy + ch // 2], fill=h_rgba or (250, 204, 21, 255))

        elif style == "highlighter_box":
            pill_col = (h_rgba or (59, 130, 246, 255)) if is_act else (236, 72, 153, 255)
            _draw_rotated_pill(img, w_cx, cy, tw + 2 * pad_x + 4, th + 2 * pad_y + 4, pill_col, angle_deg=0.0, radius=14)
            _dtxt(w_cx, cy, w_txt, t_rgba or (255, 255, 255, 255))

        elif style == "deep_diver":
            ink = (h_rgba or (18, 18, 22, 255)) if idx_w <= active_idx else (150, 150, 158, 255)
            _dtxt(w_cx, cy, w_txt, ink)

        elif style == "backdrop":
            ink = (h_rgba or (253, 224, 48, 255)) if is_act else (t_rgba or (238, 210, 56, 235))
            draw.text((w_cx + 2, cy + 2), w_txt, font=font, fill=(0, 0, 0, 210), anchor="mm")
            _dtxt(w_cx, cy, w_txt, ink)

        cursor_x += tw + space_w + extra_pad_gap

    # Subtle outer shadow for non-sticker transparent styles
    if style in ("marker_lavender", "glide_red", "highlighter_box"):
        alpha = img.split()[3].filter(ImageFilter.GaussianBlur(2))
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        shadow.paste((0, 0, 0, 80), (0, 3), alpha)
        shadow.alpha_composite(img)
        return shadow
    return img


def render_pillow_caption_overlay(
    input_video: Path,
    output_video: Path,
    width: int,
    height: int,
    words: list[WordTimestamp],
    segments: list[TranscriptSegment],
    style: str,
    pos_y_for_time: Optional[Callable[[float], int]] = None,
    pos_x_override: Optional[int] = None,
    max_end_sec: Optional[float] = None,
    assets_dir: Optional[Path] = None,
    size_scale: float = 1.0,
    custom_font_file: Optional[str] = None,
    font_bold: str = "auto",
    text_rgb: Optional[tuple[int, int, int]] = None,
    hl_rgb: Optional[tuple[int, int, int]] = None,
    outline_w: int = -1,
    outline_rgb: Optional[tuple[int, int, int]] = None,
) -> Path:
    """Composite crisp Pillow RGBA caption ribbons smoothly onto video slices while preserving audio."""
    if not words and not segments:
        return input_video

    strip_h = max(170, int(round(height * 0.145 * max(0.95, size_scale))))
    cx_center = pos_x_override if pos_x_override is not None else (width // 2)
    cy_default = int(round(height * 0.74))
    hold_cap = 1.45 if pos_y_for_time else 0.85

    states: list[tuple[float, float, int, np.ndarray, np.ndarray, np.ndarray]] = []
    if words:
        for _, group, active_idx, w_start, w_end in _iter_word_events(words, 3, hold_cap, max_end_sec):
            t_mid = (w_start + w_end) / 2.0
            yc = pos_y_for_time(t_mid) if pos_y_for_time else cy_default
            y0 = max(0, min(height - strip_h, int(round(yc - strip_h // 2))))
            toks = [t.word for t in group]
            rgba_pil = _render_ribbon_image(
                width, strip_h, toks, active_idx, style, assets_dir, cx_center,
                size_scale=size_scale, custom_font_file=custom_font_file, font_bold=font_bold,
                text_rgb=text_rgb, hl_rgb=hl_rgb, outline_w=outline_w, outline_rgb=outline_rgb,
            )
            arr = np.array(rgba_pil, dtype=np.uint8)
            bgr = arr[:, :, [2, 1, 0]].astype(np.uint16)
            a_u16 = arr[:, :, 3:4].astype(np.uint16)
            states.append((w_start, w_end, y0, bgr, a_u16, 255 - a_u16))
    else:
        for idx_s, seg in enumerate(segments):
            if seg.end <= seg.start:
                continue
            s_end = min(seg.end, max_end_sec) if max_end_sec is not None else seg.end
            if s_end <= seg.start:
                continue
            yc = pos_y_for_time((seg.start + s_end) / 2.0) if pos_y_for_time else cy_default
            y0 = max(0, min(height - strip_h, int(round(yc - strip_h // 2))))
            toks = seg.text.strip().split()[:4]
            if not toks:
                continue
            rgba_pil = _render_ribbon_image(
                width, strip_h, toks, len(toks) - 1, style, assets_dir, cx_center,
                size_scale=size_scale, custom_font_file=custom_font_file, font_bold=font_bold,
                text_rgb=text_rgb, hl_rgb=hl_rgb, outline_w=outline_w, outline_rgb=outline_rgb,
            )
            arr = np.array(rgba_pil, dtype=np.uint8)
            bgr = arr[:, :, [2, 1, 0]].astype(np.uint16)
            a_u16 = arr[:, :, 3:4].astype(np.uint16)
            states.append((seg.start, s_end, y0, bgr, a_u16, 255 - a_u16))

    if not states:
        return input_video

    cap = cv2.VideoCapture(str(input_video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 1.0 or fps > 120.0:
        fps = 30.0

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{width}x{height}", "-pix_fmt", "bgr24", "-r", f"{fps:.3f}",
        "-i", "-",
        "-i", str(input_video),
        "-map", "0:v", "-map", "1:a?",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "17",
        "-c:a", "copy", "-shortest", str(output_video),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    s_idx = 0
    n_states = len(states)
    frame_idx = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            t_sec = frame_idx / fps
            while s_idx < n_states and states[s_idx][1] < t_sec:
                s_idx += 1
            if s_idx < n_states and states[s_idx][0] <= t_sec <= states[s_idx][1]:
                _, _, y0, bgr_u16, a_u16, inv_u16 = states[s_idx]
                roi = frame[y0 : y0 + strip_h, :]
                frame[y0 : y0 + strip_h, :] = ((bgr_u16 * a_u16 + roi.astype(np.uint16) * inv_u16) // 255).astype(np.uint8)
            proc.stdin.write(frame.tobytes())
            frame_idx += 1
    finally:
        cap.release()
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"Pillow caption composite failed:\n{stderr_out[-600:]}")
    return output_video
