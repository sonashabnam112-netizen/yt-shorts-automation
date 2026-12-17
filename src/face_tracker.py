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
                        if cur_state["mode"] == "split" and not is_cut and non_split_streak < 3:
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
    y1 = int(_clamp(cy_px - crop_h // 2, 0, max(0, src_h - crop_h)))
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
    """Apply 'single' active-speaker tracking or 'split' 2-person podcast crop via FFmpeg pipe."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_centers: list[float] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames)
    else:
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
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
) -> tuple[Path, list[bool], float]:
    """Render rounded speaker card(s) on a clean light canvas; returns (path, is_split_frames, fps)."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_centers: list[float] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames)
    elif mode == "single":
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

    # Geometry for 1080x1920:
    # - Split: 200px center gap (y=860..1060) between top & bottom cards for captions at y=960
    # - Single: card at y=220..1280, leaving clean light margin below for captions at y=1440
    split_boxes = [
        (50, 130, 980, 730, 34),
        (50, 1060, 980, 730, 34),
    ]
    single_boxes = [(50, 220, 980, 1060, 36)]

    split_bg, split_slots = _build_light_canvas_with_shadows(target_w, target_h, split_boxes)
    single_bg, single_slots = _build_light_canvas_with_shadows(target_w, target_h, single_boxes)

    is_split_frames = [
        (mode == "split" and bool(split_timeline) and st["mode"] == "split")
        for st in (split_timeline if split_timeline else [{"mode": "single"}] * max(total_frames, 1))
    ]

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        if mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                out = split_bg.copy()
                top_card = _crop_box_around(
                    frame, st["lx"], st["ly"], 980, 730, max_width_frac=0.48, x_bounds=(0.0, 0.495)
                )
                bot_card = _crop_box_around(
                    frame, st["rx"], st["ry"], 980, 730, max_width_frac=0.48, x_bounds=(0.505, 1.0)
                )
                _paste_card(out, top_card, split_slots[0])
                _paste_card(out, bot_card, split_slots[1])
                return out
            out = single_bg.copy()
            card = _crop_box_around(frame, st["cx"], st["cy"], 980, 1060)
            _paste_card(out, card, single_slots[0])
            return out

        cx = (
            single_centers[idx]
            if (mode == "single" and idx < len(single_centers))
            else (single_centers[-1] if (mode == "single" and single_centers) else 0.5)
        )
        out = single_bg.copy()
        card = _crop_box_around(frame, cx, 0.45, 980, 1060)
        _paste_card(out, card, single_slots[0])
        return out

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps
