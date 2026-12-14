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


def _analyze_split_centers(video_path: Path) -> Optional[tuple[tuple[float, float], tuple[float, float]]]:
    """Find median left-speaker and right-speaker centers for 2-person podcast split."""
    cap = cv2.VideoCapture(str(video_path))
    left_pts: list[tuple[float, float]] = []
    right_pts: list[tuple[float, float]] = []

    mp_face = mp.solutions.face_detection
    with mp_face.FaceDetection(model_selection=1, min_detection_confidence=0.5) as detector:
        idx = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if idx % 10 == 0:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = detector.process(rgb)
                if res.detections and len(res.detections) >= 2:
                    det_centers = []
                    for d in res.detections[:2]:
                        bb = d.location_data.relative_bounding_box
                        cx = bb.xmin + bb.width / 2.0
                        cy = bb.ymin + bb.height / 2.0
                        det_centers.append((cx, cy))
                    det_centers.sort(key=lambda p: p[0])
                    if det_centers[1][0] - det_centers[0][0] > 0.18:
                        left_pts.append(det_centers[0])
                        right_pts.append(det_centers[1])
            idx += 1

    cap.release()
    if len(left_pts) < 3 or len(right_pts) < 3:
        return None

    lx = float(np.median([p[0] for p in left_pts]))
    ly = float(np.median([p[1] for p in left_pts]))
    rx = float(np.median([p[0] for p in right_pts]))
    ry = float(np.median([p[1] for p in right_pts]))
    return (lx, ly), (rx, ry)


def _crop_box_around(
    frame: np.ndarray,
    norm_cx: float,
    norm_cy: float,
    out_w: int,
    out_h: int,
) -> np.ndarray:
    src_h, src_w = frame.shape[:2]
    target_ratio = out_w / out_h
    src_ratio = src_w / src_h

    if src_ratio > target_ratio:
        crop_h = src_h
        crop_w = int(round(src_h * target_ratio))
    else:
        crop_w = src_w
        crop_h = int(round(src_w / target_ratio))

    cx_px = int(round(norm_cx * src_w))
    cy_px = int(round(norm_cy * src_h))

    x1 = int(_clamp(cx_px - crop_w // 2, 0, max(0, src_w - crop_w)))
    y1 = int(_clamp(cy_px - crop_h // 2, 0, max(0, src_h - crop_h)))
    cropped = frame[y1 : y1 + crop_h, x1 : x1 + crop_w]
    return cv2.resize(cropped, (out_w, out_h), interpolation=cv2.INTER_LINEAR)


def render_tracked_crop(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> Path:
    """Apply 'single' active-speaker tracking or 'split' 2-person podcast crop via FFmpeg pipe."""
    cap = cv2.VideoCapture(str(input_clip))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    cap.release()

    split_centers = None
    if mode == "split":
        split_centers = _analyze_split_centers(input_clip)
        if split_centers is None:
            print("[face_tracker] Fewer than 2 distinct speakers detected; falling back to single speaker.")
            mode = "single"

    single_centers: list[float] = []
    if mode == "single":
        single_centers = _analyze_active_speaker_centers(input_clip, fps, total_frames)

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

            if mode == "split" and split_centers is not None:
                (lx, ly), (rx, ry) = split_centers
                half_h = target_h // 2
                top = _crop_box_around(frame, lx, ly, target_w, half_h)
                bottom = _crop_box_around(frame, rx, ry, target_w, target_h - half_h)
                out_frame = np.vstack([top, bottom])
            else:
                cx = single_centers[idx] if idx < len(single_centers) else (single_centers[-1] if single_centers else 0.5)
                out_frame = _crop_box_around(frame, cx, 0.45, target_w, target_h)

            proc.stdin.write(out_frame.tobytes())
            idx += 1
    finally:
        cap.release()
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg tracked crop failed ({rc}): {stderr_out[-600:]}")

    return output_clip
