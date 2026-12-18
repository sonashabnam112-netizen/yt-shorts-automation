"""CPU-efficient MediaPipe active-speaker tracking and 2-person podcast split screen."""

from __future__ import annotations

import subprocess
from collections import deque
from pathlib import Path
from typing import Optional

import cv2
import mediapipe as mp
import numpy as np

SAMPLE_EVERY_N_FRAMES = 4
EMA_ALPHA = 0.18
SPEAKER_SWITCH_COOLDOWN_SEC = 0.45
SCENE_CUT_MAD_THRESHOLD = 18.0
SNAP_DISTANCE_THRESHOLD = 0.20


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _lip_open_ratio(landmarks) -> float:
    """Normalized vertical distance between inner upper lip (13) and lower lip (14)."""
    upper = landmarks[13]
    lower = landmarks[14]
    forehead = landmarks[10]
    chin = landmarks[152]
    face_h = max(abs(chin.y - forehead.y), 1e-4)
    return abs(lower.y - upper.y) / face_h


def _face_center_x(landmarks) -> float:
    xs = [landmarks[i].x for i in (1, 33, 263, 152, 10)]
    return sum(xs) / len(xs)


def _face_center_xy(landmarks) -> tuple[float, float]:
    xs = [landmarks[i].x for i in (1, 33, 263, 152, 10)]
    ys = [landmarks[i].y for i in (1, 33, 263, 152, 10)]
    return sum(xs) / len(xs), sum(ys) / len(ys)


def _analyze_active_speaker_centers(
    video_path: Path,
    fps: float,
    total_frames: int,
) -> list[float]:
    """Return normalized [0..1] X-center per frame following the active speaker."""
    cap = cv2.VideoCapture(str(video_path))
    centers: list[float] = [0.5] * max(total_frames, 1)

    mp_face_mesh = mp.solutions.face_mesh
    smooth_x = 0.5
    active_slot_x: Optional[float] = None
    last_switch_frame = -9999
    cooldown_frames = int(SPEAKER_SWITCH_COOLDOWN_SEC * fps)

    # Track short history of mouth activity for left/center/right buckets
    bucket_activity: dict[int, deque[float]] = {
        0: deque(maxlen=5),
        1: deque(maxlen=5),
        2: deque(maxlen=5),
    }
    prev_small_gray: Optional[np.ndarray] = None

    with mp_face_mesh.FaceMesh(
        static_image_mode=False,
        max_num_faces=3,
        refine_landmarks=False,
        min_detection_confidence=0.5,
        min_tracking_confidence=0.5,
    ) as face_mesh:
        frame_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break

            if frame_idx % SAMPLE_EVERY_N_FRAMES == 0:
                small_gray = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
                is_scene_cut = False
                if prev_small_gray is not None:
                    mad = float(np.mean(np.abs(small_gray.astype(np.float32) - prev_small_gray.astype(np.float32))))
                    if mad > SCENE_CUT_MAD_THRESHOLD:
                        is_scene_cut = True
                        for dq in bucket_activity.values():
                            dq.clear()
                prev_small_gray = small_gray

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = face_mesh.process(rgb)
                if res.multi_face_landmarks:
                    best_x = smooth_x
                    best_score = -1.0

                    for face_lm in res.multi_face_landmarks:
                        lm = face_lm.landmark
                        cx = _clamp(_face_center_x(lm), 0.05, 0.95)
                        lip = _lip_open_ratio(lm)
                        bucket = 0 if cx < 0.35 else (2 if cx > 0.65 else 1)
                        bucket_activity[bucket].append(lip)
                        hist = list(bucket_activity[bucket])
                        # Frame-to-frame lip delta + variance separates talking from static smiling
                        deltas = [abs(hist[i] - hist[i - 1]) for i in range(1, len(hist))]
                        motion = float(np.mean(deltas)) if deltas else 0.0
                        activity = motion * 4.0 + (float(np.std(hist)) * 2.5 if hist else 0.0) + lip * 0.5
                        if activity > best_score:
                            best_score = activity
                            best_x = cx

                    if active_slot_x is None or is_scene_cut:
                        active_slot_x = best_x
                        smooth_x = best_x
                        last_switch_frame = frame_idx
                    elif abs(best_x - active_slot_x) > SNAP_DISTANCE_THRESHOLD:
                        if (frame_idx - last_switch_frame) >= cooldown_frames:
                            active_slot_x = best_x
                            # Snap immediately across cuts/split-seams instead of panning slowly
                            smooth_x = best_x
                            last_switch_frame = frame_idx
                    else:
                        active_slot_x = best_x
                        smooth_x = EMA_ALPHA * best_x + (1.0 - EMA_ALPHA) * smooth_x

            if frame_idx < len(centers):
                centers[frame_idx] = smooth_x
            frame_idx += 1

    cap.release()
    return centers


def _analyze_split_timeline(
    video_path: Path,
    total_frames: int,
) -> list[dict]:
    """
    Per-frame layout timeline for 'split' mode:
    - When 2 distinct speakers are visible -> split top (left speaker) & bottom (right speaker).
    - When only 1 speaker is visible (single closeup) -> full-frame single crop (no duplicate clone).
    """
    cap = cv2.VideoCapture(str(video_path))
    timeline: list[dict] = [{"mode": "single", "cx": 0.5, "cy": 0.45}] * max(total_frames, 1)

    mp_face = mp.solutions.face_detection
    prev_small_gray: Optional[np.ndarray] = None
    cur_state: dict = {"mode": "single", "cx": 0.5, "cy": 0.45}
    has_first_detection = False
    non_split_streak = 0

    with mp_face.FaceDetection(model_selection=1, min_detection_confidence=0.55) as detector:
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break

            if idx % SAMPLE_EVERY_N_FRAMES == 0:
                small_gray = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
                is_cut = False
                if prev_small_gray is not None:
                    mad = float(np.mean(np.abs(small_gray.astype(np.float32) - prev_small_gray.astype(np.float32))))
                    if mad > SCENE_CUT_MAD_THRESHOLD:
                        is_cut = True
                prev_small_gray = small_gray

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = detector.process(rgb)
                if res.detections:
                    pts = []
                    for d in res.detections:
                        bb = d.location_data.relative_bounding_box
                        cx = _clamp(bb.xmin + bb.width / 2.0, 0.05, 0.95)
                        cy = _clamp(bb.ymin + bb.height / 2.0, 0.10, 0.85)
                        area = max(0.0, bb.width * bb.height)
                        pts.append((cx, cy, area))

                    # Keep up to 2 largest faces separated horizontally (ignore tiny background posters)
                    pts.sort(key=lambda p: p[2], reverse=True)
                    has_two_real_faces = (
                        len(pts) >= 2
                        and abs(pts[0][0] - pts[1][0]) >= 0.22
                        and pts[1][2] >= pts[0][2] * 0.25
                    )
                    if has_two_real_faces:
                        has_first_detection = True
                        non_split_streak = 0
                        two = sorted(pts[:2], key=lambda p: p[0])
                        target = {
                            "mode": "split",
                            "lx": two[0][0],
                            "ly": two[0][1],
                            "rx": two[1][0],
                            "ry": two[1][1],
                        }
                        if cur_state["mode"] != "split" or is_cut:
                            cur_state = target
                        else:
                            cur_state = {
                                "mode": "split",
                                "lx": EMA_ALPHA * target["lx"] + (1.0 - EMA_ALPHA) * cur_state["lx"],
                                "ly": EMA_ALPHA * target["ly"] + (1.0 - EMA_ALPHA) * cur_state["ly"],
                                "rx": EMA_ALPHA * target["rx"] + (1.0 - EMA_ALPHA) * cur_state["rx"],
                                "ry": EMA_ALPHA * target["ry"] + (1.0 - EMA_ALPHA) * cur_state["ry"],
                            }
                    else:
                        non_split_streak += 1
                        cx, cy, _ = pts[0]
                        if not has_first_detection:
                            has_first_detection = True
                            cur_state = {"mode": "single", "cx": cx, "cy": cy}
                        elif cur_state["mode"] == "split" and not is_cut and non_split_streak < 3:
                            # Hold split briefly if 1 face momentarily turns away without a camera cut
                            pass
                        elif cur_state["mode"] != "single" or is_cut or abs(cx - cur_state["cx"]) > SNAP_DISTANCE_THRESHOLD:
                            cur_state = {"mode": "single", "cx": cx, "cy": cy}
                        else:
                            cur_state = {
                                "mode": "single",
                                "cx": EMA_ALPHA * cx + (1.0 - EMA_ALPHA) * cur_state["cx"],
                                "cy": EMA_ALPHA * cy + (1.0 - EMA_ALPHA) * cur_state["cy"],
                            }

            if idx < len(timeline):
                timeline[idx] = cur_state
            idx += 1

    cap.release()
    return timeline


def _crop_box_around(
    frame: np.ndarray,
    norm_cx: float,
    norm_cy: float,
    out_w: int,
    out_h: int,
    max_width_frac: float = 1.0,
    x_bounds: tuple[float, float] = (0.0, 1.0),
    anchor_y: float = 0.5,
) -> np.ndarray:
    src_h, src_w = frame.shape[:2]
    target_ratio = out_w / out_h
    src_ratio = src_w / src_h

    bound_min_px = int(round(src_w * x_bounds[0]))
    bound_max_px = int(round(src_w * x_bounds[1]))
    avail_w = max(2, bound_max_px - bound_min_px)

    max_w = min(avail_w, int(round(src_w * max_width_frac)))
    if src_ratio > target_ratio:
        crop_h = src_h
        crop_w = int(round(src_h * target_ratio))
    else:
        crop_w = src_w
        crop_h = int(round(src_w / target_ratio))

    if crop_w > max_w:
        crop_w = max_w
        crop_h = min(src_h, max(2, int(round(crop_w / target_ratio))))

    cx_px = int(round(norm_cx * src_w))
    cy_px = int(round(norm_cy * src_h))

    x1 = int(_clamp(cx_px - crop_w // 2, bound_min_px, max(bound_min_px, bound_max_px - crop_w)))
    y1 = int(_clamp(cy_px - int(round(crop_h * anchor_y)), 0, max(0, src_h - crop_h)))
    cropped = frame[y1 : y1 + crop_h, x1 : x1 + crop_w]
    return cv2.resize(cropped, (out_w, out_h), interpolation=cv2.INTER_LINEAR)


def _pipe_frames_to_ffmpeg(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    fps: float,
    build_frame,
) -> Path:
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{target_w}x{target_h}",
        "-r",
        f"{fps:.4f}",
        "-i",
        "-",
        "-i",
        str(input_clip),
        "-map",
        "0:v:0",
        "-map",
        "1:a?",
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
        "-shortest",
        str(output_clip),
    ]

    proc = subprocess.Popen(ffmpeg_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None

    cap = cv2.VideoCapture(str(input_clip))
    idx = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            out_frame = build_frame(frame, idx)
            proc.stdin.write(out_frame.tobytes())
            idx += 1
    finally:
        cap.release()
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg video pipe failed ({rc}): {stderr_out[-600:]}")

    return output_clip


def _probe_video_meta(video_path: Path) -> tuple[float, int]:
    cap = cv2.VideoCapture(str(video_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()
    return fps, total_frames


def render_tracked_crop(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> Path:
    """Apply 'single', 'split' (smart), or 'fixed_split' (50/50 static) crop via FFmpeg pipe."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_centers: list[float] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames)
    elif mode == "single":
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        if mode == "fixed_split":
            half_h = target_h // 2
            top = _crop_box_around(frame, 0.25, 0.45, target_w, half_h, max_width_frac=0.50, x_bounds=(0.0, 0.50))
            bottom = _crop_box_around(
                frame, 0.75, 0.45, target_w, target_h - half_h, max_width_frac=0.50, x_bounds=(0.50, 1.0)
            )
            return np.vstack([top, bottom])
        if mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                half_h = target_h // 2
                top = _crop_box_around(
                    frame, st["lx"], st["ly"], target_w, half_h, max_width_frac=0.48, x_bounds=(0.0, 0.495)
                )
                bottom = _crop_box_around(
                    frame,
                    st["rx"],
                    st["ry"],
                    target_w,
                    target_h - half_h,
                    max_width_frac=0.48,
                    x_bounds=(0.505, 1.0),
                )
                return np.vstack([top, bottom])
            return _crop_box_around(frame, st["cx"], st["cy"], target_w, target_h)
        cx = single_centers[idx] if idx < len(single_centers) else (single_centers[-1] if single_centers else 0.5)
        return _crop_box_around(frame, cx, 0.45, target_w, target_h)

    return _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)


def _make_rounded_mask(w: int, h: int, radius: int) -> np.ndarray:
    """Return smooth anti-aliased uint8 alpha mask (h, w) via 2x supersampling."""
    sw, sh, sr = w * 2, h * 2, radius * 2
    mask = np.zeros((sh, sw), dtype=np.uint8)
    cv2.rectangle(mask, (sr, 0), (sw - sr, sh), 255, -1)
    cv2.rectangle(mask, (0, sr), (sw, sh - sr), 255, -1)
    for cx, cy in ((sr, sr), (sw - sr, sr), (sr, sh - sr), (sw - sr, sh - sr)):
        cv2.circle(mask, (cx, cy), sr, 255, -1)
    return cv2.resize(mask, (w, h), interpolation=cv2.INTER_AREA)


def _build_light_canvas_with_shadows(
    target_w: int,
    target_h: int,
    boxes: list[tuple[int, int, int, int, int]],
) -> tuple[np.ndarray, list[tuple[int, int, int, int, np.ndarray, np.ndarray]]]:
    """Precompute soft off-white canvas with baked drop-shadows and reusable alpha masks."""
    grad = np.linspace(0.0, 1.0, target_h, dtype=np.float32)[:, None, None]
    top_bgr = np.array([247, 245, 244], dtype=np.float32)   # #F4F5F7
    bot_bgr = np.array([240, 234, 229], dtype=np.float32)   # #E5EAF0
    canvas = (top_bgr * (1.0 - grad) + bot_bgr * grad).astype(np.uint8)
    canvas = np.broadcast_to(canvas, (target_h, target_w, 3)).copy()

    # Bake soft Gaussian drop shadow for each card box onto the static canvas
    shadow_layer = np.zeros((target_h, target_w), dtype=np.float32)
    slot_masks: list[tuple[int, int, int, int, np.ndarray, np.ndarray]] = []
    for x, y, w, h, r in boxes:
        mask = _make_rounded_mask(w, h, r)
        sy = min(target_h - h, y + 12)
        shadow_layer[sy : sy + h, x : x + w] = np.maximum(
            shadow_layer[sy : sy + h, x : x + w], mask.astype(np.float32) / 255.0
        )
        alpha_u16 = mask[:, :, None].astype(np.uint16)
        inv_u16 = (255 - mask)[:, :, None].astype(np.uint16)
        slot_masks.append((x, y, w, h, alpha_u16, inv_u16))

    shadow_blur = cv2.GaussianBlur(shadow_layer, (45, 45), 14) * 0.14
    canvas = np.clip(canvas.astype(np.float32) * (1.0 - shadow_blur[:, :, None]), 0, 255).astype(np.uint8)
    return canvas, slot_masks


def _paste_card(
    canvas: np.ndarray,
    card_img: np.ndarray,
    slot: tuple[int, int, int, int, np.ndarray, np.ndarray],
) -> None:
    x, y, w, h, alpha_u16, inv_u16 = slot
    roi = canvas[y : y + h, x : x + w]
    blended = (card_img.astype(np.uint16) * alpha_u16 + roi.astype(np.uint16) * inv_u16) // 255
    canvas[y : y + h, x : x + w] = blended.astype(np.uint8)


def render_card_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render rounded speaker card(s) proportionally for any aspect ratio."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_centers: list[float] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames)
    elif mode == "single":
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

    is_landscape = target_w > target_h
    if is_landscape:
        pad_x = int(round(target_w * 0.04))
        gap_x = int(round(target_w * 0.025))
        sw = (target_w - 2 * pad_x - gap_x) // 2
        sh = int(round(target_h * 0.68))
        sy = int(round(target_h * 0.08))
        split_boxes = [
            (pad_x, sy, sw, sh, 28),
            (pad_x + sw + gap_x, sy, sw, sh, 28),
        ]
        s_w = int(round(target_w * 0.72))
        s_h = int(round(target_h * 0.72))
        single_boxes = [((target_w - s_w) // 2, int(round(target_h * 0.06)), s_w, s_h, 30)]
        y_split = sy + sh + int(round((target_h - sy - sh) * 0.45))
        y_single = int(round(target_h * 0.88))
    else:
        pad_x = int(round(target_w * 0.046))
        cw = target_w - 2 * pad_x
        top_y = int(round(target_h * 0.065))
        gap_h = max(110, int(round(target_h * 0.105)))
        ch = max(100, (target_h - 2 * top_y - gap_h) // 2)
        bot_y = top_y + ch + gap_h
        split_boxes = [
            (pad_x, top_y, cw, ch, 30),
            (pad_x, bot_y, cw, ch, 30),
        ]
        s_y = int(round(target_h * 0.105))
        s_h = int(round(target_h * 0.56))
        single_boxes = [(pad_x, s_y, cw, s_h, 32)]
        y_split = target_h // 2
        y_single = s_y + s_h + int(round((target_h - s_y - s_h) * 0.30))

    split_bg, split_slots = _build_light_canvas_with_shadows(target_w, target_h, split_boxes)
    single_bg, single_slots = _build_light_canvas_with_shadows(target_w, target_h, single_boxes)

    sp_w, sp_h = split_boxes[0][2], split_boxes[0][3]
    sg_w, sg_h = single_boxes[0][2], single_boxes[0][3]

    is_split_frames = [
        True
        if mode == "fixed_split"
        else (mode == "split" and bool(split_timeline) and st["mode"] == "split")
        for st in (split_timeline if split_timeline else [{"mode": "single"}] * max(total_frames, 1))
    ]

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        if mode == "fixed_split":
            out = split_bg.copy()
            top_card = _crop_box_around(frame, 0.25, 0.45, sp_w, sp_h, max_width_frac=0.50, x_bounds=(0.0, 0.50))
            bot_card = _crop_box_around(frame, 0.75, 0.45, sp_w, sp_h, max_width_frac=0.50, x_bounds=(0.50, 1.0))
            _paste_card(out, top_card, split_slots[0])
            _paste_card(out, bot_card, split_slots[1])
            return out
        if mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                out = split_bg.copy()
                top_card = _crop_box_around(
                    frame, st["lx"], st["ly"], sp_w, sp_h, max_width_frac=0.48, x_bounds=(0.0, 0.495)
                )
                bot_card = _crop_box_around(
                    frame, st["rx"], st["ry"], sp_w, sp_h, max_width_frac=0.48, x_bounds=(0.505, 1.0)
                )
                _paste_card(out, top_card, split_slots[0])
                _paste_card(out, bot_card, split_slots[1])
                return out
            out = single_bg.copy()
            card = _crop_box_around(frame, st["cx"], st["cy"], sg_w, sg_h, anchor_y=0.38)
            _paste_card(out, card, single_slots[0])
            return out

        cx = (
            single_centers[idx]
            if (mode == "single" and idx < len(single_centers))
            else (single_centers[-1] if (mode == "single" and single_centers) else 0.5)
        )
        out = single_bg.copy()
        card = _crop_box_around(frame, cx, 0.45, sg_w, sg_h, anchor_y=0.38)
        _paste_card(out, card, single_slots[0])
        return out

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": y_split, "y_single": y_single}


def _make_rounded_border_rgba(w: int, h: int, radius: int, thickness: int) -> np.ndarray:
    """Return RGBA border strip with subtle purple-to-cyan neon glow."""
    outer = _make_rounded_mask(w, h, radius)
    inner = np.zeros((h, w), dtype=np.uint8)
    iw, ih = max(2, w - 2 * thickness), max(2, h - 2 * thickness)
    ir = max(1, radius - thickness)
    inner[thickness : thickness + ih, thickness : thickness + iw] = _make_rounded_mask(iw, ih, ir)
    ring_alpha = cv2.subtract(outer, inner)

    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    y_grad = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    # Soft violet-white top -> cyan-pink bottom rim
    r_ch = (210 * (1.0 - y_grad) + 235 * y_grad).astype(np.uint8)
    g_ch = (180 * (1.0 - y_grad) + 210 * y_grad).astype(np.uint8)
    b_ch = (255 * (1.0 - y_grad) + 245 * y_grad).astype(np.uint8)
    rgba[:, :, 0] = b_ch
    rgba[:, :, 1] = g_ch
    rgba[:, :, 2] = r_ch
    rgba[:, :, 3] = ring_alpha
    return rgba


def _alpha_composite_rgba(canvas: np.ndarray, overlay_rgba: np.ndarray, x: int = 0, y: int = 0) -> None:
    oh, ow = overlay_rgba.shape[:2]
    roi = canvas[y : y + oh, x : x + ow]
    a = overlay_rgba[:, :, 3:4].astype(np.uint16)
    inv = (255 - overlay_rgba[:, :, 3:4]).astype(np.uint16)
    blended = (overlay_rgba[:, :, :3].astype(np.uint16) * a + roi.astype(np.uint16) * inv) // 255
    canvas[y : y + oh, x : x + ow] = blended.astype(np.uint8)


def _apply_frosted_pill(
    canvas: np.ndarray,
    x: int,
    y: int,
    w: int,
    h: int,
    pill_mask_u16: np.ndarray,
    pill_inv_u16: np.ndarray,
    border_rgba: np.ndarray,
    tint_bgr: tuple[int, int, int] = (58, 48, 46),
    tint_strength: float = 0.42,
) -> None:
    roi = canvas[y : y + h, x : x + w]
    small = cv2.resize(roi, (max(8, w // 6), max(8, h // 6)), interpolation=cv2.INTER_AREA)
    blurred = cv2.resize(cv2.GaussianBlur(small, (9, 9), 4), (w, h), interpolation=cv2.INTER_LINEAR)
    tinted = (blurred.astype(np.float32) * (1.0 - tint_strength) + np.array(tint_bgr, dtype=np.float32) * tint_strength).astype(np.uint8)
    blended = (tinted.astype(np.uint16) * pill_mask_u16 + roi.astype(np.uint16) * pill_inv_u16) // 255
    canvas[y : y + h, x : x + w] = blended.astype(np.uint8)
    _alpha_composite_rgba(canvas, border_rgba, x, y)


def _build_stacked_glass_backdrop_rgba(target_w: int, target_h: int) -> np.ndarray:
    """Precompute tilted stacked glass card silhouettes behind the main frame."""
    layer = np.zeros((target_h, target_w, 4), dtype=np.uint8)
    cx, cy = target_w // 2, target_h // 2 + int(round(target_h * 0.005))
    bw = int(round(target_w * 0.80))
    bh = int(round(target_h * 0.70))
    x0, y0 = cx - bw // 2, cy - bh // 2
    for angle, alpha_fill in ((-5.5, 42), (4.5, 52)):
        card = np.zeros((target_h, target_w), dtype=np.uint8)
        card[y0 : y0 + bh, x0 : x0 + bw] = _make_rounded_mask(bw, bh, 38)
        rot_m = cv2.getRotationMatrix2D((cx, cy), angle, 1.0)
        rot_mask = cv2.warpAffine(card, rot_m, (target_w, target_h))
        edge = cv2.Canny(rot_mask, 50, 150)
        edge = cv2.dilate(edge, np.ones((2, 2), np.uint8))

        fill_a = ((rot_mask.astype(np.uint16) * alpha_fill) // 255).astype(np.uint8)
        layer[:, :, 0] = np.maximum(layer[:, :, 0], 195)
        layer[:, :, 1] = np.maximum(layer[:, :, 1], 180)
        layer[:, :, 2] = np.maximum(layer[:, :, 2], 190)
        layer[:, :, 3] = np.clip(layer[:, :, 3].astype(np.uint16) + fill_a, 0, 220).astype(np.uint8)
        layer[edge > 0, 0:3] = (235, 225, 240)
        layer[edge > 0, 3] = np.maximum(layer[edge > 0, 3], 130)
    return layer


def render_glass_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
    show_player_ui: bool = False,
) -> tuple[Path, list[bool], float, dict]:
    """Render Glassmorphic Podcast Cards layout proportionally for any aspect ratio."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_centers: list[float] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames)
    elif mode == "single":
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

    is_split_frames = [
        True
        if mode == "fixed_split"
        else (mode == "split" and bool(split_timeline) and st["mode"] == "split")
        for st in (split_timeline if split_timeline else [{"mode": "single"}] * max(total_frames, 1))
    ]

    is_landscape = target_w > target_h
    stacked_rgba = _build_stacked_glass_backdrop_rgba(target_w, target_h)
    frame_x = int(round(target_w * (0.08 if is_landscape else 0.10)))
    frame_y = int(round(target_h * (0.14 if is_landscape else 0.13)))
    frame_w = target_w - 2 * frame_x
    frame_h = target_h - 2 * frame_y
    frame_mask = _make_rounded_mask(frame_w, frame_h, 34)
    frame_a = frame_mask[:, :, None].astype(np.uint16)
    frame_inv = (255 - frame_mask)[:, :, None].astype(np.uint16)
    frame_border = _make_rounded_border_rgba(frame_w, frame_h, 34, 4)

    # Proportional pill geometry
    top_w = min(680, int(round(target_w * 0.64)))
    top_h = max(54, int(round(target_h * 0.039)))
    top_x = (target_w - top_w) // 2
    top_y = max(18, (frame_y - top_h) // 2)

    mid_w = min(920, int(round(target_w * 0.85)))
    mid_h = max(108, int(round(target_h * 0.088)))
    mid_x = (target_w - mid_w) // 2
    mid_y = (target_h - mid_h) // 2 if not is_landscape else (frame_y + frame_h - mid_h // 2)
    low_y = (
        mid_y
        if is_landscape
        else (frame_y + frame_h - mid_h - max(28, int(round(frame_h * 0.045))))
    )

    bot_w = min(890, int(round(target_w * 0.83)))
    bot_h = max(62, int(round(target_h * 0.044)))
    bot_x = (target_w - bot_w) // 2
    bot_y = frame_y + frame_h + max(18, (target_h - frame_y - frame_h - bot_h) // 2)

    pills = {}
    for key, (px, py, pw, ph, pr) in (
        ("top", (top_x, top_y, top_w, top_h, top_h // 2)),
        ("mid", (mid_x, mid_y, mid_w, mid_h, 28)),
        ("mid_low", (mid_x, low_y, mid_w, mid_h, 28)),
        ("bot", (bot_x, bot_y, bot_w, bot_h, bot_h // 2)),
    ):
        pm = _make_rounded_mask(pw, ph, pr)
        pills[key] = (
            px,
            py,
            pw,
            ph,
            pm[:, :, None].astype(np.uint16),
            (255 - pm)[:, :, None].astype(np.uint16),
            _make_rounded_border_rgba(pw, ph, pr, 2),
        )

    pad_in = 10
    gap_in = 12
    if is_landscape:
        slot_w = (frame_w - 2 * pad_in - gap_in) // 2
        slot_h = frame_h - 2 * pad_in
        single_slot_w = frame_w - 2 * pad_in
        single_slot_h = slot_h
    else:
        slot_w = frame_w - 2 * pad_in
        top_slot_h = (frame_h - 2 * pad_in - gap_in) // 2
        bot_slot_h = frame_h - 2 * pad_in - gap_in - top_slot_h
        single_slot_w = slot_w
        single_slot_h = frame_h - 2 * pad_in

    bar_x0 = bot_x + 88
    bar_x1 = bot_x + bot_w - 295
    bar_h = 8
    bar_y = bot_y + (bot_h - bar_h) // 2
    bar_w = max(80, bar_x1 - bar_x0)
    bar_t = np.linspace(0.0, 1.0, bar_w, dtype=np.float32)
    bar_grad = np.zeros((bar_h, bar_w, 3), dtype=np.uint8)
    bar_grad[:, :, 0] = (245 * (1.0 - bar_t) + 190 * bar_t).astype(np.uint8)
    bar_grad[:, :, 1] = (225 * (1.0 - bar_t) + 100 * bar_t).astype(np.uint8)
    bar_grad[:, :, 2] = (50 * (1.0 - bar_t) + 255 * bar_t).astype(np.uint8)

    bg_small_w = max(160, target_w // 4)
    bg_small_h = max(160, target_h // 4)

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        bg_crop = _crop_box_around(frame, 0.5, 0.5, bg_small_w, bg_small_h)
        bg_blur = cv2.GaussianBlur(bg_crop, (33, 33), 12)
        canvas = (cv2.resize(bg_blur, (target_w, target_h), interpolation=cv2.INTER_LINEAR).astype(np.float32) * 0.48).astype(np.uint8)

        _alpha_composite_rgba(canvas, stacked_rgba, 0, 0)

        inner = np.full((frame_h, frame_w, 3), (26, 22, 32), dtype=np.uint8)
        use_split = False
        lx, ly, rx, ry = 0.25, 0.45, 0.75, 0.45
        scx, scy = 0.5, 0.45

        if mode == "fixed_split":
            use_split = True
        elif mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                use_split = True
                lx, ly, rx, ry = st["lx"], st["ly"], st["rx"], st["ry"]
            else:
                scx, scy = st["cx"], st["cy"]
        elif mode == "single" and single_centers:
            scx = single_centers[idx] if idx < len(single_centers) else single_centers[-1]

        if use_split:
            x_b_l = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            x_b_r = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            if is_landscape:
                left_c = _crop_box_around(frame, lx, ly, slot_w, slot_h, max_width_frac=0.50, x_bounds=x_b_l)
                right_c = _crop_box_around(frame, rx, ry, slot_w, slot_h, max_width_frac=0.50, x_bounds=x_b_r)
                inner[pad_in : pad_in + slot_h, pad_in : pad_in + slot_w] = left_c
                inner[pad_in : pad_in + slot_h, pad_in + slot_w + gap_in : pad_in + slot_w + gap_in + slot_w] = right_c
            else:
                top_c = _crop_box_around(frame, lx, ly, slot_w, top_slot_h, max_width_frac=0.50, x_bounds=x_b_l)
                bot_c = _crop_box_around(frame, rx, ry, slot_w, bot_slot_h, max_width_frac=0.50, x_bounds=x_b_r)
                inner[pad_in : pad_in + top_slot_h, pad_in : pad_in + slot_w] = top_c
                inner[pad_in + top_slot_h + gap_in : pad_in + top_slot_h + gap_in + bot_slot_h, pad_in : pad_in + slot_w] = bot_c
        else:
            single_c = _crop_box_around(frame, scx, scy, single_slot_w, single_slot_h, anchor_y=0.30)
            inner[pad_in : pad_in + single_slot_h, pad_in : pad_in + single_slot_w] = single_c

        roi = canvas[frame_y : frame_y + frame_h, frame_x : frame_x + frame_w]
        canvas[frame_y : frame_y + frame_h, frame_x : frame_x + frame_w] = (
            (inner.astype(np.uint16) * frame_a + roi.astype(np.uint16) * frame_inv) // 255
        ).astype(np.uint8)
        _alpha_composite_rgba(canvas, frame_border, frame_x, frame_y)

        if show_player_ui:
            tx, ty, tw, th, t_a, t_inv, t_b = pills["top"]
            _apply_frosted_pill(canvas, tx, ty, tw, th, t_a, t_inv, t_b, tint_bgr=(45, 38, 42), tint_strength=0.45)
            bar_colors = ((240, 220, 90), (245, 170, 210), (240, 220, 90), (220, 140, 245))
            bar_heights = (14, 24, 18, 12)
            for bi, (bc, bh) in enumerate(zip(bar_colors, bar_heights)):
                bx = tx + 34 + bi * 7
                pulse = int(4 * np.sin(idx * 0.25 + bi))
                cur_h = max(8, bh + pulse)
                cv2.line(canvas, (bx, ty + th // 2 - cur_h // 2), (bx, ty + th // 2 + cur_h // 2), bc, 3, cv2.LINE_AA)

        mx, my, mw, mh, m_a, m_inv, m_b = pills["mid" if use_split else "mid_low"]
        _apply_frosted_pill(canvas, mx, my, mw, mh, m_a, m_inv, m_b, tint_bgr=(64, 54, 58), tint_strength=0.40)

        if show_player_ui:
            bx, by, bw_p, bh_p, b_a, b_inv, b_b = pills["bot"]
            _apply_frosted_pill(canvas, bx, by, bw_p, bh_p, b_a, b_inv, b_b, tint_bgr=(48, 42, 46), tint_strength=0.48)
            cv2.rectangle(canvas, (bx + 42, by + bh_p // 2 - 13), (bx + 48, by + bh_p // 2 + 13), (240, 240, 245), -1)
            cv2.rectangle(canvas, (bx + 54, by + bh_p // 2 - 13), (bx + 60, by + bh_p // 2 + 13), (240, 240, 245), -1)
            cv2.rectangle(canvas, (bar_x0, bar_y), (bar_x1, bar_y + bar_h), (145, 140, 150), -1)
            prog = _clamp(idx / max(total_frames - 1, 1), 0.02, 1.0)
            fill_w = max(4, int(round(bar_w * prog)))
            canvas[bar_y : bar_y + bar_h, bar_x0 : bar_x0 + fill_w] = bar_grad[:, :fill_w]
            knob_x = bar_x0 + fill_w
            cv2.circle(canvas, (knob_x, bar_y + bar_h // 2), 11, (240, 180, 255), -1, cv2.LINE_AA)
            cv2.circle(canvas, (knob_x, bar_y + bar_h // 2), 6, (255, 255, 255), -1, cv2.LINE_AA)
            sx, sy = bx + bw_p - 102, by + bh_p // 2
            pts_spk = np.array([[sx - 10, sy - 6], [sx - 3, sy - 6], [sx + 5, sy - 13], [sx + 5, sy + 13], [sx - 3, sy + 6], [sx - 10, sy + 6]])
            cv2.fillPoly(canvas, [pts_spk], (240, 240, 245))
            cv2.ellipse(canvas, (sx + 7, sy), (7, 10), 0, -50, 50, (240, 240, 245), 2, cv2.LINE_AA)
            kmx, kmy = bx + bw_p - 52, by + bh_p // 2 - 13
            pts_bm = np.array([[kmx, kmy], [kmx + 18, kmy], [kmx + 18, kmy + 26], [kmx + 9, kmy + 18], [kmx, kmy + 26]])
            cv2.polylines(canvas, [pts_bm], True, (240, 240, 245), 2, cv2.LINE_AA)

        return canvas

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    layout_meta = {
        "y_split": mid_y + mid_h // 2,
        "y_single": low_y + mid_h // 2,
        "hdr_pos": (top_x + top_w // 2 + 22, top_y + top_h // 2),
        "timer_pos": (bar_x1 + 92, bot_y + bot_h // 2),
    }
    return output_clip, is_split_frames, fps, layout_meta
