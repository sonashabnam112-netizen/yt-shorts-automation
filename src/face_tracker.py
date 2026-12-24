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
EMA_ALPHA = 0.14
SPEAKER_SWITCH_COOLDOWN_SEC = 0.85
GLIDE_DURATION_SEC = 0.42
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


def _analyze_active_speaker_tracks(
    video_path: Path,
    fps: float,
    total_frames: int,
) -> list[tuple[float, float, float, float]]:
    """
    Return per-frame (cx, cy, bound_lo, bound_hi) following the active speaker cleanly:
    - Isolates silent co-hosts via (bound_lo, bound_hi) when 2 speakers share a wide shot.
    - Applies strict 0.85s hysteresis so minor reactions don't steal focus.
    - Snaps instantly across hard camera cuts, or uses smooth 0.42s S-curve pan within same wide shot.
    """
    cap = cv2.VideoCapture(str(video_path))
    n_frames = max(total_frames, 1)
    tracks: list[tuple[float, float, float, float]] = [(0.5, 0.44, 0.0, 1.0)] * n_frames

    mp_face_mesh = mp.solutions.face_mesh
    cur_state = (0.5, 0.44, 0.0, 1.0)
    active_slot_x: Optional[float] = None
    active_bucket: Optional[int] = None
    last_switch_frame = -9999
    cooldown_frames = max(1, int(round(SPEAKER_SWITCH_COOLDOWN_SEC * fps)))
    glide_frames = max(6, int(round(GLIDE_DURATION_SEC * fps)))

    glide_start_f = -1
    glide_end_f = -1
    glide_from = cur_state
    glide_to = cur_state

    bucket_activity: dict[int, deque[float]] = {
        0: deque(maxlen=6),
        1: deque(maxlen=6),
        2: deque(maxlen=6),
    }
    bucket_scores: dict[int, float] = {0: 0.0, 1: 0.0, 2: 0.0}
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
                        bucket_scores = {0: 0.0, 1: 0.0, 2: 0.0}
                prev_small_gray = small_gray

                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                res = face_mesh.process(rgb)
                if res.multi_face_landmarks:
                    best_x, best_y = cur_state[0], cur_state[1]
                    best_bucket = 1
                    best_score = -1.0
                    faces_info: list[tuple[float, float, float, float]] = []

                    for face_lm in res.multi_face_landmarks:
                        lm = face_lm.landmark
                        fcx, fcy = _face_center_xy(lm)
                        cx = _clamp(fcx, 0.05, 0.95)
                        cy = _clamp(fcy, 0.14, 0.80)
                        fmin_x = _clamp(min(lm[i].x for i in (33, 234, 152)), 0.0, 1.0)
                        fmax_x = _clamp(max(lm[i].x for i in (263, 454, 152)), 0.0, 1.0)
                        faces_info.append((cx, cy, fmin_x, fmax_x))

                        lip = _lip_open_ratio(lm)
                        bucket = 0 if cx < 0.38 else (2 if cx > 0.62 else 1)
                        bucket_activity[bucket].append(lip)
                        hist = list(bucket_activity[bucket])
                        deltas = [abs(hist[i] - hist[i - 1]) for i in range(1, len(hist))]
                        motion = float(np.mean(deltas)) if deltas else 0.0
                        activity = motion * 4.5 + (float(np.std(hist)) * 2.5 if hist else 0.0) + lip * 0.45
                        bucket_scores[bucket] = activity
                        if activity > best_score:
                            best_score = activity
                            best_x, best_y = cx, cy
                            best_bucket = bucket

                    # Isolate active speaker away from silent co-host whenever 2+ faces share wide frame
                    faces_info.sort(key=lambda f: f[0])
                    t_lo, t_hi = 0.0, 1.0
                    if len(faces_info) >= 2 and (faces_info[-1][0] - faces_info[0][0]) >= 0.22:
                        left_f, right_f = faces_info[0], faces_info[-1]
                        sep_mid = _clamp((left_f[3] + right_f[2]) * 0.5, 0.40, 0.60)
                        if best_x <= sep_mid:
                            t_lo = 0.0
                            t_hi = _clamp(min(right_f[2] - 0.05, max(sep_mid, left_f[3] + 0.14)), 0.44, 0.58)
                        else:
                            t_lo = _clamp(max(left_f[3] + 0.05, min(sep_mid, right_f[2] - 0.14)), 0.42, 0.56)
                            t_hi = 1.0

                    if active_slot_x is None or is_scene_cut:
                        active_slot_x = best_x
                        active_bucket = best_bucket
                        cur_state = (best_x, best_y, t_lo, t_hi)
                        glide_end_f = -1
                        last_switch_frame = frame_idx
                    elif abs(best_x - active_slot_x) > SNAP_DISTANCE_THRESHOLD:
                        cur_b_score = bucket_scores.get(active_bucket if active_bucket is not None else 1, 0.0)
                        strong_takeover = best_score > (cur_b_score * 1.25 + 0.015)
                        if (frame_idx - last_switch_frame) >= cooldown_frames and strong_takeover:
                            active_slot_x = best_x
                            active_bucket = best_bucket
                            glide_from = cur_state
                            glide_to = (best_x, best_y, t_lo, t_hi)
                            glide_start_f = frame_idx
                            glide_end_f = frame_idx + glide_frames
                            last_switch_frame = frame_idx
                    else:
                        active_slot_x = best_x
                        active_bucket = best_bucket
                        target = (best_x, best_y, t_lo, t_hi)
                        if frame_idx >= glide_end_f:
                            cur_state = (
                                EMA_ALPHA * target[0] + (1.0 - EMA_ALPHA) * cur_state[0],
                                EMA_ALPHA * target[1] + (1.0 - EMA_ALPHA) * cur_state[1],
                                EMA_ALPHA * target[2] + (1.0 - EMA_ALPHA) * cur_state[2],
                                EMA_ALPHA * target[3] + (1.0 - EMA_ALPHA) * cur_state[3],
                            )
                        else:
                            glide_to = target

            if frame_idx <= glide_end_f and glide_end_f > glide_start_f:
                t = _clamp((frame_idx - glide_start_f) / float(glide_end_f - glide_start_f), 0.0, 1.0)
                u = t * t * (3.0 - 2.0 * t)  # Smoothstep S-curve
                cur_state = (
                    glide_from[0] + (glide_to[0] - glide_from[0]) * u,
                    glide_from[1] + (glide_to[1] - glide_from[1]) * u,
                    glide_from[2] + (glide_to[2] - glide_from[2]) * u,
                    glide_from[3] + (glide_to[3] - glide_from[3]) * u,
                )

            if frame_idx < n_frames:
                tracks[frame_idx] = cur_state
            frame_idx += 1

    cap.release()
    return tracks


def _analyze_active_speaker_centers(
    video_path: Path,
    fps: float,
    total_frames: int,
) -> list[float]:
    """Return normalized [0..1] X-center per frame following the active speaker."""
    return [tr[0] for tr in _analyze_active_speaker_tracks(video_path, fps, total_frames)]


def _smooth_split_timeline(timeline: list[dict], fps: float = 30.0) -> list[dict]:
    """Suppress brief false split flashes (<0.55s) and bridge momentary single-face dropouts (<0.35s)."""
    n = len(timeline)
    if n <= 2:
        return timeline

    out = list(timeline)
    min_split_len = max(8, int(round(fps * 0.55)))
    min_drop_len = max(4, int(round(fps * 0.35)))

    def _runs(seq: list[dict]) -> list[tuple[str, int, int]]:
        runs: list[tuple[str, int, int]] = []
        s = 0
        for i in range(1, len(seq)):
            if seq[i]["mode"] != seq[s]["mode"]:
                runs.append((seq[s]["mode"], s, i))
                s = i
        runs.append((seq[s]["mode"], s, len(seq)))
        return runs

    # Pass 1: Bridge short 'single' dropouts inside active 'split' stretches
    for mode, a, b in _runs(out):
        if mode == "single" and (b - a) < min_drop_len and a > 0 and b < n:
            if out[a - 1]["mode"] == "split" and out[b]["mode"] == "split":
                span = max(1, b - a + 1)
                sa, sb = out[a - 1], out[b]
                for k in range(a, b):
                    t = (k - a + 1) / span
                    out[k] = {
                        "mode": "split",
                        "lx": sa["lx"] + t * (sb["lx"] - sa["lx"]),
                        "ly": sa["ly"] + t * (sb["ly"] - sa["ly"]),
                        "rx": sa["rx"] + t * (sb["rx"] - sa["rx"]),
                        "ry": sa["ry"] + t * (sb["ry"] - sa["ry"]),
                    }

    # Pass 2: Suppress brief phantom 'split' islands (e.g. false frame-0/poster detections)
    for mode, a, b in _runs(out):
        if mode == "split" and (b - a) < min_split_len:
            repl = out[b] if (b < n and out[b]["mode"] == "single") else (out[a - 1] if a > 0 else {"mode": "single", "cx": 0.5, "cy": 0.45})
            if repl.get("mode") == "single":
                for k in range(a, b):
                    out[k] = dict(repl)

    return out


def _analyze_split_timeline(
    video_path: Path,
    total_frames: int,
    fps: float = 30.0,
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

    with mp_face.FaceDetection(model_selection=1, min_detection_confidence=0.62) as detector:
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
                        and pts[1][2] >= pts[0][2] * 0.30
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
    return _smooth_split_timeline(timeline, fps=fps)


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
    single_tracks: list[tuple[float, float, float, float]] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames, fps=fps)
    elif mode == "single":
        single_tracks = _analyze_active_speaker_tracks(input_clip, fps, total_frames)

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
                    frame, st["lx"], st["ly"], target_w, half_h, max_width_frac=0.48, x_bounds=(0.0, 0.495), anchor_y=0.45
                )
                bottom = _crop_box_around(
                    frame,
                    st["rx"],
                    st["ry"],
                    target_w,
                    target_h - half_h,
                    max_width_frac=0.48,
                    x_bounds=(0.505, 1.0),
                    anchor_y=0.45,
                )
                return np.vstack([top, bottom])
            return _crop_box_around(frame, st["cx"], st["cy"], target_w, target_h, anchor_y=0.34)
        cx, cy, blo, bhi = (
            single_tracks[idx]
            if idx < len(single_tracks)
            else (single_tracks[-1] if single_tracks else (0.5, 0.38, 0.0, 1.0))
        )
        return _crop_box_around(frame, cx, cy, target_w, target_h, x_bounds=(blo, bhi), anchor_y=0.34)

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
    """Precompute warm cream editorial paper canvas with crisp white photo borders & soft drop-shadows."""
    grad = np.linspace(0.0, 1.0, target_h, dtype=np.float32)[:, None, None]
    top_bgr = np.array([234, 241, 246], dtype=np.float32)   # Warm #F6F1EA in BGR
    bot_bgr = np.array([216, 228, 236], dtype=np.float32)   # Warm #ECE4D8 in BGR
    canvas = (top_bgr * (1.0 - grad) + bot_bgr * grad).astype(np.uint8)
    canvas = np.broadcast_to(canvas, (target_h, target_w, 3)).copy()
    # Subtle warm paper texture grain
    rng = np.random.default_rng(108)
    grain = rng.normal(0.0, 2.0, (target_h, target_w, 1)).astype(np.float32)
    canvas = np.clip(canvas.astype(np.float32) + grain, 195.0, 250.0).astype(np.uint8)

    shadow_layer = np.zeros((target_h, target_w), dtype=np.float32)
    slot_masks: list[tuple[int, int, int, int, np.ndarray, np.ndarray]] = []
    border_pad = 7
    for x, y, w, h, r in boxes:
        bx0 = max(0, x - border_pad)
        by0 = max(0, y - border_pad)
        bx1 = min(target_w, x + w + border_pad)
        by1 = min(target_h, y + h + border_pad)
        bw, bh = max(2, bx1 - bx0), max(2, by1 - by0)
        bmask = _make_rounded_mask(bw, bh, r + 4)
        sy = min(target_h - bh, by0 + 12)
        shadow_layer[sy : sy + bh, bx0 : bx0 + bw] = np.maximum(
            shadow_layer[sy : sy + bh, bx0 : bx0 + bw], bmask.astype(np.float32) / 255.0
        )

        mask = _make_rounded_mask(w, h, r)
        alpha_u16 = mask[:, :, None].astype(np.uint16)
        inv_u16 = (255 - mask)[:, :, None].astype(np.uint16)
        slot_masks.append((x, y, w, h, alpha_u16, inv_u16))

    shadow_blur = cv2.GaussianBlur(shadow_layer, (45, 45), 14) * 0.16
    canvas = np.clip(canvas.astype(np.float32) * (1.0 - shadow_blur[:, :, None]), 0, 255).astype(np.uint8)
    # Paint crisp white photo frame border behind each rounded cutout
    for x, y, w, h, r in boxes:
        bx0 = max(0, x - border_pad)
        by0 = max(0, y - border_pad)
        bx1 = min(target_w, x + w + border_pad)
        by1 = min(target_h, y + h + border_pad)
        bw, bh = max(2, bx1 - bx0), max(2, by1 - by0)
        bmask = _make_rounded_mask(bw, bh, r + 4)[:, :, None].astype(np.uint16)
        binv = 255 - bmask
        roi = canvas[by0:by1, bx0:bx1].astype(np.uint16)
        canvas[by0:by1, bx0:bx1] = ((255 * bmask + roi * binv) // 255).astype(np.uint8)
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
    single_tracks: list[tuple[float, float, float, float]] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames, fps=fps)
    elif mode == "single":
        single_tracks = _analyze_active_speaker_tracks(input_clip, fps, total_frames)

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

        cx, cy, blo, bhi = (
            single_tracks[idx]
            if (mode == "single" and idx < len(single_tracks))
            else (single_tracks[-1] if (mode == "single" and single_tracks) else (0.5, 0.44, 0.0, 1.0))
        )
        out = single_bg.copy()
        card = _crop_box_around(frame, cx, cy, sg_w, sg_h, x_bounds=(blo, bhi), anchor_y=0.38)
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
    single_tracks: list[tuple[float, float, float, float]] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames, fps=fps)
    elif mode == "single":
        single_tracks = _analyze_active_speaker_tracks(input_clip, fps, total_frames)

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
        scx, scy, slo, shi = 0.5, 0.44, 0.0, 1.0

        if mode == "fixed_split":
            use_split = True
        elif mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                use_split = True
                lx, ly, rx, ry = st["lx"], st["ly"], st["rx"], st["ry"]
            else:
                scx, scy = st["cx"], st["cy"]
        elif mode == "single" and single_tracks:
            scx, scy, slo, shi = single_tracks[idx] if idx < len(single_tracks) else single_tracks[-1]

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
            single_c = _crop_box_around(frame, scx, scy, single_slot_w, single_slot_h, x_bounds=(slo, shi), anchor_y=0.35)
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


def _to_editorial_bw(bgr: np.ndarray) -> np.ndarray:
    """Convert speaker cutout to punchy magazine-style high-contrast B&W."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # Soft S-curve + lifted midtones so faces pop cleanly against dark podcast studios
    graded = np.clip((gray - 124.0) * 1.18 + 128.0, 4.0, 252.0).astype(np.uint8)
    return cv2.cvtColor(graded, cv2.COLOR_GRAY2BGR)


def _torn_rect_pts(x0: int, y0: int, rw: int, rh: int, rng: np.random.Generator, jag: int = 12) -> np.ndarray:
    """Generate faceted hand-ripped paper polygon points around a rectangle."""
    pts: list[list[int]] = []
    steps_x = max(6, rw // 65)
    steps_y = max(6, rh // 65)
    for i in range(steps_x):
        t = i / steps_x
        pts.append([int(x0 + rw * t), int(y0 + rng.integers(-jag, jag + 1))])
    for i in range(steps_y):
        t = i / steps_y
        pts.append([int(x0 + rw + rng.integers(-jag, jag + 1)), int(y0 + rh * t)])
    for i in range(steps_x):
        t = i / steps_x
        pts.append([int(x0 + rw * (1.0 - t)), int(y0 + rh + rng.integers(-jag, jag + 1))])
    for i in range(steps_y):
        t = i / steps_y
        pts.append([int(x0 + rng.integers(-jag, jag + 1)), int(y0 + rh * (1.0 - t))])
    return np.array(pts, dtype=np.int32)


def _draw_dry_brush_rgba(
    w: int,
    h: int,
    p0: tuple[int, int],
    p1: tuple[int, int],
    thickness: int,
    color_bgr: tuple[int, int, int],
    rng: np.random.Generator,
) -> np.ndarray:
    """Render rough textured paint brush stroke onto RGBA layer."""
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    length = max(1.0, float(np.hypot(dx, dy)))
    nx, ny = -dy / length, dx / length

    # Layer overlapping bristles for natural dry-edge paint streaks
    for _ in range(16):
        off = float(rng.uniform(-thickness * 0.42, thickness * 0.42))
        s0 = (int(p0[0] + nx * off + rng.integers(-6, 7)), int(p0[1] + ny * off + rng.integers(-4, 5)))
        s1 = (int(p1[0] + nx * off + rng.integers(-6, 7)), int(p1[1] + ny * off + rng.integers(-4, 5)))
        bt = max(3, int(thickness * rng.uniform(0.18, 0.34)))
        alpha = int(rng.integers(140, 235))
        mask = np.zeros((h, w), dtype=np.uint8)
        cv2.line(mask, s0, s1, 255, bt, cv2.LINE_AA)
        # Dry speckles along bristle ends
        m_idx = mask > 0
        rgba[m_idx, 0:3] = color_bgr
        rgba[m_idx, 3] = np.maximum(rgba[m_idx, 3], alpha)
    return rgba


def _draw_ink_arrow(
    canvas: np.ndarray,
    p0: tuple[int, int],
    p1: tuple[int, int],
    thickness: int,
    rng: np.random.Generator,
) -> None:
    """Draw a sketchy hand-drawn black ink arrow pointing from p0 -> p1."""
    ink = (22, 20, 22)
    mid = (
        (p0[0] + p1[0]) // 2 + int(rng.integers(-4, 5)),
        (p0[1] + p1[1]) // 2 + int(rng.integers(-4, 5)),
    )
    cv2.line(canvas, p0, mid, ink, thickness, cv2.LINE_AA)
    cv2.line(canvas, mid, p1, ink, max(2, thickness - 1), cv2.LINE_AA)

    ang = float(np.arctan2(p0[1] - p1[1], p0[0] - p1[0]))
    head_len = max(18, thickness * 5)
    for spread in (0.48, -0.52):
        hx = int(p1[0] + head_len * np.cos(ang + spread))
        hy = int(p1[1] + head_len * np.sin(ang + spread))
        cv2.line(canvas, p1, (hx, hy), ink, thickness, cv2.LINE_AA)


def _draw_ink_splatters(canvas: np.ndarray, w: int, h: int, rng: np.random.Generator) -> None:
    """Scatter subtle editorial ink splatters in header/footer corners."""
    ink = (24, 22, 24)
    zones = [
        (int(w * 0.05), int(w * 0.30), int(h * 0.14), int(h * 0.25)),
        (int(w * 0.72), int(w * 0.95), int(h * 0.14), int(h * 0.26)),
        (int(w * 0.05), int(w * 0.30), int(h * 0.76), int(h * 0.87)),
        (int(w * 0.72), int(w * 0.95), int(h * 0.75), int(h * 0.87)),
    ]
    for zx0, zx1, zy0, zy1 in zones:
        for _ in range(18):
            sx = int(rng.integers(zx0, max(zx0 + 2, zx1)))
            sy = int(rng.integers(zy0, max(zy0 + 2, zy1)))
            r = int(rng.choice([1, 1, 2, 2, 3, 4]))
            cv2.circle(canvas, (sx, sy), r, ink, -1, cv2.LINE_AA)
        # Short dry ink flick line
        lx = int(rng.integers(zx0, max(zx0 + 2, zx1)))
        ly = int(rng.integers(zy0, max(zy0 + 2, zy1)))
        cv2.line(
            canvas,
            (lx, ly),
            (lx + int(rng.integers(-28, 29)), ly + int(rng.integers(-14, 15))),
            ink,
            2,
            cv2.LINE_AA,
        )


def _make_collage_paper_bg(w: int, h: int, seed: int) -> np.ndarray:
    """Build textured cream vintage paper background with subtle grain."""
    rng = np.random.default_rng(seed)
    base = np.full((h, w, 3), (232, 240, 244), dtype=np.float32)  # #F4F0E8 in BGR
    coarse = rng.normal(0.0, 4.5, (max(16, h // 12), max(16, w // 12), 1)).astype(np.float32)
    coarse = cv2.resize(coarse, (w, h), interpolation=cv2.INTER_CUBIC)
    fine = rng.normal(0.0, 2.5, (h, w, 1)).astype(np.float32)
    paper = np.clip(base + coarse[:, :, None] + fine, 212.0, 250.0).astype(np.uint8)
    _draw_ink_splatters(paper, w, h, rng)
    return paper


def render_collage_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Torn-Paper Editorial Zine Collage layout across any aspect ratio."""
    fps, total_frames = _probe_video_meta(input_clip)

    split_timeline: list[dict] = []
    single_tracks: list[tuple[float, float, float, float]] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames, fps=fps)
    elif mode == "single":
        single_tracks = _analyze_active_speaker_tracks(input_clip, fps, total_frames)

    is_split_frames = [
        True
        if mode == "fixed_split"
        else (mode == "split" and bool(split_timeline) and st["mode"] == "split")
        for st in (split_timeline if split_timeline else [{"mode": "single"}] * max(total_frames, 1))
    ]

    is_landscape = target_w > target_h
    wiggle_variants = 4
    wiggle_step = max(4, int(round(fps / 6.0)))  # ~6fps stop-motion collage wiggle

    # Color palette (BGR) matching editorial zine style
    col_grey_paper = (194, 198, 200)
    col_yellow_paper = (20, 200, 246)
    col_rim_paper = (228, 236, 240)
    col_blue_paint = (218, 86, 28)
    col_red_paint = (44, 40, 214)

    if is_landscape:
        top_hdr_y = int(round(target_h * 0.085))
        cap_y = int(round(target_h * 0.905))
        # Split horizontal slots + large centered single cutout
        sp_w = int(round(target_w * 0.37))
        sp_h = int(round(target_h * 0.61))
        sp_y = int(round(target_h * 0.175))
        sp_l_x = int(round(target_w * 0.105))
        sp_r_x = target_w - sp_l_x - sp_w

        sg_w = int(round(target_w * 0.56))
        sg_h = int(round(target_h * 0.63))
        sg_x = (target_w - sg_w) // 2
        sg_y = int(round(target_h * 0.165))
    else:
        top_hdr_y = int(round(target_h * 0.095))
        cap_y = int(round(target_h * 0.895))
        sp_w = int(round(target_w * 0.68))
        sp_h = int(round(target_h * 0.29))
        sp_x = (target_w - sp_w) // 2
        sp_top_y = int(round(target_h * 0.18))
        sp_bot_y = int(round(target_h * 0.51))

        sg_w = int(round(target_w * 0.72))
        sg_h = int(round(target_h * 0.55))
        sg_x = (target_w - sg_w) // 2
        sg_y = int(round(target_h * 0.205))

    def _build_cutout_mask(cw: int, ch: int, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
        pad = 10
        poly = _torn_rect_pts(pad, pad, cw - 2 * pad, ch - 2 * pad, rng, jag=9)
        mask = np.zeros((ch, cw), dtype=np.uint8)
        cv2.fillPoly(mask, [poly], 255)
        rim = cv2.dilate(mask, np.ones((7, 7), np.uint8))
        rim_ring = cv2.subtract(rim, mask)
        return mask, rim_ring

    def _paste_torn(canvas: np.ndarray, crop: np.ndarray, px: int, py: int, mask: np.ndarray, rim: np.ndarray) -> None:
        ch, cw = crop.shape[:2]
        roi = canvas[py : py + ch, px : px + cw]
        # Subtle grey backing shadow offset
        roi[rim > 0] = col_rim_paper
        m_a = (mask > 0)[:, :, None]
        canvas[py : py + ch, px : px + cw] = np.where(m_a, crop, roi)

    # Pre-build 4 stop-motion variants for split & single layouts (fast O(1) lookup per frame)
    split_bgs: list[np.ndarray] = []
    single_bgs: list[np.ndarray] = []
    split_fg_overlays: list[np.ndarray] = []
    single_fg_overlays: list[np.ndarray] = []
    sp_masks_a: list[tuple[np.ndarray, np.ndarray]] = []
    sp_masks_b: list[tuple[np.ndarray, np.ndarray]] = []
    sg_masks: list[tuple[np.ndarray, np.ndarray]] = []

    for v in range(wiggle_variants):
        rng = np.random.default_rng(700 + v * 37)
        base_paper = _make_collage_paper_bg(target_w, target_h, seed=900 + v * 19)

        # --- Split Variant ---
        bg_sp = base_paper.copy()
        fg_sp = np.zeros((target_h, target_w, 4), dtype=np.uint8)
        if is_landscape:
            g1 = _torn_rect_pts(sp_l_x - 14, sp_y - 12, sp_w + 26, sp_h + 24, rng, jag=13)
            g2 = _torn_rect_pts(sp_r_x - 12, sp_y - 12, sp_w + 26, sp_h + 24, rng, jag=13)
            cv2.fillPoly(bg_sp, [g1, g2], col_grey_paper)
            # Center yellow torn strip bridging left & right cutouts
            y_poly = _torn_rect_pts(target_w // 2 - int(target_w * 0.06), int(sp_y + sp_h * 0.12), int(target_w * 0.12), int(sp_h * 0.76), rng, jag=14)
            cv2.fillPoly(fg_sp, [y_poly], (*col_yellow_paper, 245))
            _draw_ink_arrow(bg_sp, (sp_l_x - 58, sp_y + 70), (sp_l_x + 4, sp_y + 100), 5, rng)
            _draw_ink_arrow(bg_sp, (sp_r_x + sp_w + 58, sp_y + sp_h - 70), (sp_r_x + sp_w - 4, sp_y + sp_h - 100), 5, rng)
            b1 = _draw_dry_brush_rgba(target_w, target_h, (sp_l_x - 45, sp_y + sp_h - 40), (sp_l_x + 80, sp_y + sp_h - 80), 46, col_blue_paint, rng)
            r1 = _draw_dry_brush_rgba(target_w, target_h, (sp_r_x + sp_w - 80, sp_y + 55), (sp_r_x + sp_w + 48, sp_y + 20), 44, col_red_paint, rng)
            for ov in (b1, r1):
                m = ov[:, :, 3] > 0
                fg_sp[m] = ov[m]
        else:
            g_top = _torn_rect_pts(sp_x - 16, sp_top_y - 12, sp_w + 32, sp_h + 24, rng, jag=14)
            g_bot = _torn_rect_pts(sp_x - 16, sp_bot_y - 12, sp_w + 32, sp_h + 24, rng, jag=14)
            cv2.fillPoly(bg_sp, [g_top, g_bot], col_grey_paper)
            # Bold yellow torn paper center accent overlapping seam
            y_poly = _torn_rect_pts(
                sp_x + int(sp_w * 0.14),
                sp_top_y + sp_h - int(target_h * 0.042),
                int(sp_w * 0.72),
                int(target_h * 0.115),
                rng,
                jag=16,
            )
            cv2.fillPoly(fg_sp, [y_poly], (*col_yellow_paper, 242))

            # Blue & Red dry-brush paint strokes peeking over torn margins
            stroke_specs = [
                ((sp_x + sp_w - 60, sp_top_y + int(sp_h * 0.56)), (sp_x + sp_w + 78, sp_top_y + int(sp_h * 0.45)), col_blue_paint),
                ((sp_x - 74, sp_bot_y + int(sp_h * 0.14)), (sp_x + 70, sp_bot_y + int(sp_h * 0.04)), col_blue_paint),
                ((sp_x - 84, sp_bot_y + int(sp_h * 0.25)), (sp_x + 56, sp_bot_y + int(sp_h * 0.15)), col_red_paint),
                ((sp_x + sp_w - 50, sp_bot_y + int(sp_h * 0.06)), (sp_x + sp_w + 88, sp_bot_y - int(sp_h * 0.03)), col_blue_paint),
                ((sp_x + sp_w - 36, sp_bot_y + int(sp_h * 0.17)), (sp_x + sp_w + 96, sp_bot_y + int(sp_h * 0.09)), col_red_paint),
            ]
            for p0, p1, col in stroke_specs:
                st_ov = _draw_dry_brush_rgba(target_w, target_h, p0, p1, max(28, int(target_w * 0.038)), col, rng)
                m = st_ov[:, :, 3] > 0
                fg_sp[m] = st_ov[m]

            # Sketchy black ink arrows pointing inward at both speakers
            _draw_ink_arrow(bg_sp, (sp_x - 84, sp_top_y + int(sp_h * 0.25)), (sp_x + 10, sp_top_y + int(sp_h * 0.34)), 5, rng)
            _draw_ink_arrow(bg_sp, (sp_x + sp_w + 76, sp_top_y + int(sp_h * 0.12)), (sp_x + sp_w - 14, sp_top_y + int(sp_h * 0.27)), 5, rng)
            _draw_ink_arrow(bg_sp, (sp_x - 76, sp_bot_y + int(sp_h * 0.68)), (sp_x + 14, sp_bot_y + int(sp_h * 0.56)), 5, rng)
            _draw_ink_arrow(bg_sp, (sp_x + sp_w + 74, sp_bot_y + int(sp_h * 0.78)), (sp_x + sp_w - 10, sp_bot_y + int(sp_h * 0.64)), 5, rng)

        split_bgs.append(bg_sp)
        split_fg_overlays.append(fg_sp)
        sp_masks_a.append(_build_cutout_mask(sp_w, sp_h, rng))
        sp_masks_b.append(_build_cutout_mask(sp_w, sp_h, rng))

        # --- Single Variant ---
        bg_sg = base_paper.copy()
        fg_sg = np.zeros((target_h, target_w, 4), dtype=np.uint8)
        g_sg = _torn_rect_pts(sg_x - 18, sg_y - 16, sg_w + 36, sg_h + 32, rng, jag=15)
        y_sg = _torn_rect_pts(sg_x + int(sg_w * 0.08), sg_y + sg_h - int(target_h * 0.055), int(sg_w * 0.84), int(target_h * 0.115), rng, jag=16)
        cv2.fillPoly(bg_sg, [g_sg], col_grey_paper)
        cv2.fillPoly(bg_sg, [y_sg], col_yellow_paper)

        s1 = _draw_dry_brush_rgba(target_w, target_h, (sg_x - 68, sg_y + int(sg_h * 0.74)), (sg_x + 74, sg_y + int(sg_h * 0.66)), max(30, int(target_w * 0.04)), col_blue_paint, rng)
        s2 = _draw_dry_brush_rgba(target_w, target_h, (sg_x - 78, sg_y + int(sg_h * 0.84)), (sg_x + 58, sg_y + int(sg_h * 0.77)), max(30, int(target_w * 0.04)), col_red_paint, rng)
        s3 = _draw_dry_brush_rgba(target_w, target_h, (sg_x + sg_w - 64, sg_y + int(sg_h * 0.25)), (sg_x + sg_w + 72, sg_y + int(sg_h * 0.16)), max(30, int(target_w * 0.04)), col_blue_paint, rng)
        s4 = _draw_dry_brush_rgba(target_w, target_h, (sg_x + sg_w - 50, sg_y + int(sg_h * 0.35)), (sg_x + sg_w + 84, sg_y + int(sg_h * 0.27)), max(30, int(target_w * 0.04)), col_red_paint, rng)
        for st_ov in (s1, s2, s3, s4):
            m = st_ov[:, :, 3] > 0
            fg_sg[m] = st_ov[m]

        _draw_ink_arrow(bg_sg, (sg_x - 78, sg_y + int(sg_h * 0.26)), (sg_x + 12, sg_y + int(sg_h * 0.36)), 5, rng)
        _draw_ink_arrow(bg_sg, (sg_x + sg_w + 76, sg_y + int(sg_h * 0.68)), (sg_x + sg_w - 10, sg_y + int(sg_h * 0.56)), 5, rng)

        single_bgs.append(bg_sg)
        single_fg_overlays.append(fg_sg)
        sg_masks.append(_build_cutout_mask(sg_w, sg_h, rng))

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        v = (idx // wiggle_step) % wiggle_variants
        use_split = False
        lx, ly, rx, ry = 0.25, 0.44, 0.75, 0.44
        scx, scy, slo, shi = 0.5, 0.44, 0.0, 1.0

        if mode == "fixed_split":
            use_split = True
        elif mode == "split" and split_timeline:
            st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
            if st["mode"] == "split":
                use_split = True
                lx, ly, rx, ry = st["lx"], st["ly"], st["rx"], st["ry"]
            else:
                scx, scy = st["cx"], st["cy"]
        elif mode == "single" and single_tracks:
            scx, scy, slo, shi = single_tracks[idx] if idx < len(single_tracks) else single_tracks[-1]

        if use_split:
            canvas = split_bgs[v].copy()
            x_b_l = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            x_b_r = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            crop_a = _to_editorial_bw(_crop_box_around(frame, lx, ly, sp_w, sp_h, max_width_frac=0.50, x_bounds=x_b_l, anchor_y=0.38))
            crop_b = _to_editorial_bw(_crop_box_around(frame, rx, ry, sp_w, sp_h, max_width_frac=0.50, x_bounds=x_b_r, anchor_y=0.38))
            ma, ra = sp_masks_a[v]
            mb, rb = sp_masks_b[v]
            if is_landscape:
                _paste_torn(canvas, crop_a, sp_l_x, sp_y, ma, ra)
                _paste_torn(canvas, crop_b, sp_r_x, sp_y, mb, rb)
            else:
                _paste_torn(canvas, crop_a, sp_x, sp_top_y, ma, ra)
                _paste_torn(canvas, crop_b, sp_x, sp_bot_y, mb, rb)
            _alpha_composite_rgba(canvas, split_fg_overlays[v], 0, 0)
            return canvas

        canvas = single_bgs[v].copy()
        crop_s = _to_editorial_bw(_crop_box_around(frame, scx, scy, sg_w, sg_h, x_bounds=(slo, shi), anchor_y=0.36))
        ms, rs = sg_masks[v]
        _paste_torn(canvas, crop_s, sg_x, sg_y, ms, rs)
        _alpha_composite_rgba(canvas, single_fg_overlays[v], 0, 0)
        return canvas

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    layout_meta = {
        "top_hdr_pos": (target_w // 2, top_hdr_y),
        "cap_y": cap_y,
    }
    return output_clip, is_split_frames, fps, layout_meta


def _prepare_tracking_context(
    input_clip: Path,
    mode: str,
) -> tuple[float, int, list[dict], list[tuple[float, float, float, float]], list[bool]]:
    """Shared face-tracking timeline setup reused across all custom visual layouts."""
    fps, total_frames = _probe_video_meta(input_clip)
    split_timeline: list[dict] = []
    single_tracks: list[tuple[float, float, float, float]] = []
    if mode == "split":
        split_timeline = _analyze_split_timeline(input_clip, total_frames, fps=fps)
    elif mode == "single":
        single_tracks = _analyze_active_speaker_tracks(input_clip, fps, total_frames)

    is_split_frames = [
        True
        if mode == "fixed_split"
        else (mode == "split" and bool(split_timeline) and st["mode"] == "split")
        for st in (split_timeline if split_timeline else [{"mode": "single"}] * max(total_frames, 1))
    ]
    return fps, total_frames, split_timeline, single_tracks, is_split_frames


def _resolve_frame_coords(
    mode: str,
    idx: int,
    split_timeline: list[dict],
    single_tracks: list[tuple[float, float, float, float]],
) -> tuple[bool, float, float, float, float, float, float, float, float]:
    """Return (use_split, lx, ly, rx, ry, scx, scy, slo, shi) for frame idx."""
    use_split = False
    lx, ly, rx, ry = 0.25, 0.45, 0.75, 0.45
    scx, scy, slo, shi = 0.5, 0.44, 0.0, 1.0
    if mode == "fixed_split":
        use_split = True
    elif mode == "split" and split_timeline:
        st = split_timeline[idx] if idx < len(split_timeline) else split_timeline[-1]
        if st["mode"] == "split":
            use_split = True
            lx, ly, rx, ry = st["lx"], st["ly"], st["rx"], st["ry"]
        else:
            scx, scy = st["cx"], st["cy"]
    elif mode == "single" and single_tracks:
        scx, scy, slo, shi = single_tracks[idx] if idx < len(single_tracks) else single_tracks[-1]
    return use_split, lx, ly, rx, ry, scx, scy, slo, shi


def _apply_cinema_lut(bgr: np.ndarray, grade: str = "moody") -> np.ndarray:
    """Apply fast vectorized film color grading without FFmpeg double-pass overhead."""
    f = bgr.astype(np.float32) / 255.0
    if grade == "vintage":
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)[:, :, None] / 255.0
        f = f * 0.72 + gray * 0.28
        f = np.clip((f - 0.5) * 0.94 + 0.52, 0.06, 0.95)
        f[:, :, 2] = np.clip(f[:, :, 2] * 1.03, 0.0, 1.0)
        f[:, :, 0] = np.clip(f[:, :, 0] * 0.96, 0.0, 1.0)
    elif grade == "moody":
        f = np.clip((f - 0.48) * 1.18 + 0.46, 0.0, 1.0)
        f[:, :, 0] = np.clip(f[:, :, 0] * 0.95, 0.0, 1.0)
        f[:, :, 2] = np.clip(f[:, :, 2] * 1.04, 0.0, 1.0)
    elif grade == "noir":
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)[:, :, None] / 255.0
        c = np.clip((gray - 0.46) * 1.28 + 0.46, 0.0, 1.0)
        return np.repeat((c * 255.0).astype(np.uint8), 3, axis=2)
    elif grade == "warm":
        f = np.clip((f - 0.49) * 1.08 + 0.50, 0.0, 1.0)
        f[:, :, 2] = np.clip(f[:, :, 2] * 1.08 + 0.02, 0.0, 1.0)
        f[:, :, 1] = np.clip(f[:, :, 1] * 1.02, 0.0, 1.0)
        f[:, :, 0] = np.clip(f[:, :, 0] * 0.89, 0.0, 1.0)
    elif grade == "cool":
        f = np.clip((f - 0.49) * 1.10 + 0.49, 0.0, 1.0)
        f[:, :, 0] = np.clip(f[:, :, 0] * 1.08 + 0.02, 0.0, 1.0)
        f[:, :, 2] = np.clip(f[:, :, 2] * 0.91, 0.0, 1.0)
    elif grade == "vivid":
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[:, :, 1] = np.clip(hsv[:, :, 1] * 1.28, 0.0, 255.0)
        hsv[:, :, 2] = np.clip((hsv[:, :, 2] - 120.0) * 1.12 + 124.0, 0.0, 255.0)
        return cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    return (f * 255.0).astype(np.uint8)


def _extract_person_alpha_ema(
    seg_model,
    bgr_crop: np.ndarray,
    prev_alpha: Optional[np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """Compute temporally smoothed soft person foreground alpha [0..1] via SelfieSegmentation."""
    rgb = cv2.cvtColor(bgr_crop, cv2.COLOR_BGR2RGB)
    res = seg_model.process(rgb)
    if res.segmentation_mask is None:
        h, w = bgr_crop.shape[:2]
        full = np.ones((h, w), dtype=np.float32)
        return full, full
    raw = np.clip((res.segmentation_mask - 0.32) / 0.36, 0.0, 1.0).astype(np.float32)
    raw = cv2.GaussianBlur(raw, (7, 7), 2.0)
    if prev_alpha is not None and prev_alpha.shape == raw.shape:
        smooth = 0.65 * raw + 0.35 * prev_alpha
    else:
        smooth = raw
    return smooth, smooth


def _find_best_font_file(assets_dir: Optional[Path], preferred: tuple[str, ...]) -> Optional[str]:
    candidates: list[Path] = []
    if assets_dir:
        fdir = assets_dir / "fonts"
        for name in preferred:
            candidates.append(fdir / name)
    candidates.extend(
        [
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
            Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
        ]
    )
    for p in candidates:
        if p.exists():
            return str(p)
    return None


def _render_depth_title_layer(
    w: int,
    h: int,
    hero_word: str,
    y_center: int,
    assets_dir: Optional[Path] = None,
    color_bgr: tuple[int, int, int] = (42, 42, 232),
) -> np.ndarray:
    """Pre-render giant condensed bold headline layer for Text-Behind-Speaker depth compositing."""
    word = " ".join(hero_word.strip().upper().split()[:2])[:16]
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    if not word:
        return rgba
    try:
        from PIL import Image, ImageDraw, ImageFont

        font_path = _find_best_font_file(assets_dir, ("BebasNeue.ttf", "Montserrat.ttf"))
        size = int(round(w * (0.20 if len(word) <= 8 else 0.145)))
        font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
        pil_img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(pil_img)
        rgb_col = (color_bgr[2], color_bgr[1], color_bgr[0], 248)
        draw.text((w // 2, y_center), word, font=font, fill=rgb_col, anchor="mm")
        arr = np.array(pil_img, dtype=np.uint8)
        rgba[:, :, 0] = arr[:, :, 2]
        rgba[:, :, 1] = arr[:, :, 1]
        rgba[:, :, 2] = arr[:, :, 0]
        rgba[:, :, 3] = arr[:, :, 3]
        return rgba
    except Exception:
        bg = np.zeros((h, w, 3), dtype=np.uint8)
        scale = max(1.6, w / 300.0)
        cv2.putText(bg, word, (int(w * 0.08), y_center), cv2.FONT_HERSHEY_SIMPLEX, scale, color_bgr, max(6, int(w * 0.018)), cv2.LINE_AA)
        m = np.any(bg > 0, axis=2)
        rgba[m, 0:3] = bg[m]
        rgba[m, 3] = 240
        return rgba


def _draw_neon_glow_frame(
    canvas: np.ndarray,
    x: int,
    y: int,
    w: int,
    h: int,
    radius: int,
    glow_bgr: tuple[int, int, int],
    core_bgr: tuple[int, int, int],
) -> None:
    """Paint soft multi-pass outer neon aura around a rounded window on dark canvas."""
    ring = np.zeros(canvas.shape[:2], dtype=np.float32)
    outer = _make_rounded_mask(w + 10, h + 10, radius + 3)
    inner = np.zeros_like(outer)
    inner[5 : 5 + h, 5 : 5 + w] = _make_rounded_mask(w, h, radius)
    rim = cv2.subtract(outer, inner).astype(np.float32) / 255.0
    x0, y0 = max(0, x - 5), max(0, y - 5)
    x1, y1 = min(canvas.shape[1], x0 + w + 10), min(canvas.shape[0], y0 + h + 10)
    ring[y0:y1, x0:x1] = rim[: y1 - y0, : x1 - x0]
    aura = cv2.GaussianBlur(ring, (55, 55), 18) * 1.45
    core = cv2.GaussianBlur(ring, (9, 9), 2.5)
    glow_col = np.array(glow_bgr, dtype=np.float32)[None, None, :]
    core_col = np.array(core_bgr, dtype=np.float32)[None, None, :]
    out_f = canvas.astype(np.float32) + aura[:, :, None] * glow_col + core[:, :, None] * core_col * 0.85
    canvas[:] = np.clip(out_f, 0, 255).astype(np.uint8)


def render_retro_os_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Neo-Brutalist macOS Window + Graph-Paper Grid + Yellow Caption Window."""
    fps, total_frames, split_tl, single_c, is_split_frames = _prepare_tracking_context(input_clip, mode)
    is_landscape = target_w > target_h

    # Graph paper background + retro grid + floating tags
    def _make_grid_bg(slots: list[tuple[int, int, int, int, str]], cap_box: tuple[int, int, int, int]) -> tuple[np.ndarray, list]:
        bg = np.full((target_h, target_w, 3), (249, 246, 244), dtype=np.uint8)  # #F4F6F9 BGR
        grid_col = (234, 227, 221)
        step = max(36, target_w // 22)
        for gx in range(0, target_w, step):
            cv2.line(bg, (gx, 0), (gx, target_h), grid_col, 1)
        for gy in range(0, target_h, step):
            cv2.line(bg, (0, gy), (target_w, gy), grid_col, 1)

        # Retro desktop pill tags & cursor arrow accents
        bar_h = max(34, int(round(target_h * 0.026)))
        win_masks = []
        for wx, wy, ww, wh, title_txt in slots:
            # Offset solid black brutalist shadow
            cv2.rectangle(bg, (wx + 8, wy + 8), (wx + ww + 8, wy + wh + 8), (18, 18, 22), -1)
            # Window frame + chrome header bar
            cv2.rectangle(bg, (wx, wy), (wx + ww, wy + wh), (242, 244, 247), -1)
            cv2.rectangle(bg, (wx, wy), (wx + ww, wy + wh), (20, 20, 24), 3)
            cv2.line(bg, (wx, wy + bar_h), (wx + ww, wy + bar_h), (20, 20, 24), 2)
            for di, dcol in enumerate(((85, 95, 255), (60, 195, 255), (100, 210, 65))):
                cv2.circle(bg, (wx + 20 + di * 22, wy + bar_h // 2), 6, dcol, -1, cv2.LINE_AA)
            cv2.putText(bg, title_txt, (wx + ww // 2 - len(title_txt) * 5, wy + bar_h // 2 + 5), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (30, 30, 36), 1, cv2.LINE_AA)
            vx, vy, vw, vh = wx + 3, wy + bar_h + 2, ww - 6, wh - bar_h - 5
            win_masks.append((vx, vy, vw, vh))

        # Bright Yellow macOS caption bar window
        cx0, cy0, cw0, ch0 = cap_box
        c_bar_h = max(24, int(round(ch0 * 0.24)))
        cv2.rectangle(bg, (cx0 + 7, cy0 + 7), (cx0 + cw0 + 7, cy0 + ch0 + 7), (18, 18, 22), -1)
        cv2.rectangle(bg, (cx0, cy0), (cx0 + cw0, cy0 + ch0), (0, 232, 255), -1)  # #FFE800 BGR
        cv2.rectangle(bg, (cx0, cy0), (cx0 + cw0, cy0 + c_bar_h), (242, 244, 247), -1)
        cv2.rectangle(bg, (cx0, cy0), (cx0 + cw0, cy0 + ch0), (20, 20, 24), 3)
        cv2.line(bg, (cx0, cy0 + c_bar_h), (cx0 + cw0, cy0 + c_bar_h), (20, 20, 24), 2)
        for di, dcol in enumerate(((85, 95, 255), (60, 195, 255), (100, 210, 65))):
            cv2.circle(bg, (cx0 + 18 + di * 20, cy0 + c_bar_h // 2), 5, dcol, -1, cv2.LINE_AA)

        # Tiny pixel cursor pointer beside yellow window
        px_cur, py_cur = cx0 + cw0 - 65, cy0 + ch0 - 10
        pts_c = np.array([[px_cur, py_cur], [px_cur + 4, py_cur + 26], [px_cur + 12, py_cur + 20], [px_cur + 22, py_cur + 18]])
        cv2.fillPoly(bg, [pts_c], (255, 255, 255))
        cv2.polylines(bg, [pts_c], True, (20, 20, 24), 2, cv2.LINE_AA)
        return bg, win_masks

    if is_landscape:
        ww = int(round(target_w * 0.42))
        wh = int(round(target_h * 0.56))
        wy = int(round(target_h * 0.14))
        sp_slots_def = [(int(target_w * 0.06), wy, ww, wh, "HOST_CAM.MOV"), (target_w - int(target_w * 0.06) - ww, wy, ww, wh, "GUEST_CAM.MOV")]
        sg_slots_def = [(int(target_w * 0.16), int(target_h * 0.10), int(target_w * 0.68), int(target_h * 0.61), "MAIN_FEED.MOV")]
        cap_sp = (int(target_w * 0.14), int(target_h * 0.74), int(target_w * 0.72), int(target_h * 0.14))
        cap_sg = cap_sp
    else:
        ww = int(round(target_w * 0.78))
        wh = int(round(target_h * 0.285))
        wx = (target_w - ww) // 2
        sp_slots_def = [(wx, int(target_h * 0.095), ww, wh, "HOST_CAM.MOV"), (wx, int(target_h * 0.565), ww, wh, "GUEST_CAM.MOV")]
        sg_slots_def = [(wx, int(target_h * 0.13), ww, int(round(target_h * 0.53)), "MAIN_FEED.MOV")]
        cap_sp = (int(target_w * 0.08), int(target_h * 0.405), int(target_w * 0.84), int(target_h * 0.125))
        cap_sg = (int(target_w * 0.08), int(target_h * 0.695), int(target_w * 0.84), int(target_h * 0.130))

    split_bg, split_win = _make_grid_bg(sp_slots_def, cap_sp)
    single_bg, single_win = _make_grid_bg(sg_slots_def, cap_sg)

    def _cap_mid_y(cb: tuple[int, int, int, int]) -> int:
        bar_h = max(24, int(round(cb[3] * 0.24)))
        return cb[1] + bar_h + (cb[3] - bar_h) // 2

    # Gradient bottom progress pill
    pb_w = int(round(target_w * 0.74))
    pb_h = max(44, int(round(target_h * 0.033)))
    pb_x = (target_w - pb_w) // 2
    pb_y = int(round(target_h * 0.905)) if not is_landscape else int(round(target_h * 0.92))
    bar_x0, bar_x1 = pb_x + 48, pb_x + pb_w - 48
    bar_bw = max(60, bar_x1 - bar_x0)
    bar_by = pb_y + (pb_h - 8) // 2
    bt = np.linspace(0.0, 1.0, bar_bw, dtype=np.float32)
    bgrad = np.zeros((8, bar_bw, 3), dtype=np.uint8)
    bgrad[:, :, 0] = (230 * (1.0 - bt) + 245 * bt).astype(np.uint8)
    bgrad[:, :, 1] = (225 * (1.0 - bt) + 115 * bt).astype(np.uint8)
    bgrad[:, :, 2] = (50 * (1.0 - bt) + 220 * bt).astype(np.uint8)

    def _draw_retro_bar(canvas: np.ndarray, idx: int) -> None:
        cv2.rectangle(canvas, (pb_x + 4, pb_y + 4), (pb_x + pb_w + 4, pb_y + pb_h + 4), (195, 200, 210), -1)
        cv2.rectangle(canvas, (pb_x, pb_y), (pb_x + pb_w, pb_y + pb_h), (252, 252, 254), -1)
        cv2.rectangle(canvas, (pb_x, pb_y), (pb_x + pb_w, pb_y + pb_h), (30, 30, 36), 2)
        cv2.rectangle(canvas, (bar_x0, bar_by), (bar_x1, bar_by + 8), (218, 222, 230), -1)
        fw = max(4, int(round(bar_bw * _clamp(idx / max(total_frames - 1, 1), 0.03, 1.0))))
        canvas[bar_by : bar_by + 8, bar_x0 : bar_x0 + fw] = bgrad[:, :fw]
        cv2.circle(canvas, (bar_x0 + fw, bar_by + 4), 8, (255, 255, 255), -1, cv2.LINE_AA)
        cv2.circle(canvas, (bar_x0 + fw, bar_by + 4), 8, (30, 30, 36), 2, cv2.LINE_AA)

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        use_split, lx, ly, rx, ry, scx, scy, slo, shi = _resolve_frame_coords(mode, idx, split_tl, single_c)
        if use_split:
            canvas = split_bg.copy()
            xbl = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            xbr = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            vx1, vy1, vw1, vh1 = split_win[0]
            vx2, vy2, vw2, vh2 = split_win[1]
            canvas[vy1 : vy1 + vh1, vx1 : vx1 + vw1] = _crop_box_around(frame, lx, ly, vw1, vh1, max_width_frac=0.50, x_bounds=xbl)
            canvas[vy2 : vy2 + vh2, vx2 : vx2 + vw2] = _crop_box_around(frame, rx, ry, vw2, vh2, max_width_frac=0.50, x_bounds=xbr)
        else:
            canvas = single_bg.copy()
            vx, vy, vw, vh = single_win[0]
            canvas[vy : vy + vh, vx : vx + vw] = _crop_box_around(frame, scx, scy, vw, vh, x_bounds=(slo, shi), anchor_y=0.36)
        _draw_retro_bar(canvas, idx)
        return canvas

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": _cap_mid_y(cap_sp), "y_single": _cap_mid_y(cap_sg)}


def render_debate_glow_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Dark Smoke Debate Split: Cyan Top Glow vs Crimson Red Bottom Glow."""
    fps, total_frames, split_tl, single_c, is_split_frames = _prepare_tracking_context(input_clip, mode)
    is_landscape = target_w > target_h

    def _make_smoke_bg(boxes_cols: list[tuple[int, int, int, int, int, tuple[int, int, int], tuple[int, int, int]]]) -> tuple[np.ndarray, list]:
        bg = np.full((target_h, target_w, 3), (22, 18, 18), dtype=np.uint8)
        yy, xx = np.mgrid[0:target_h, 0:target_w].astype(np.float32)
        dist = np.hypot((xx - target_w * 0.5) / (target_w * 0.6), (yy - target_h * 0.5) / (target_h * 0.6))
        bg = np.clip(bg.astype(np.float32) * (1.15 - 0.35 * np.clip(dist, 0.0, 1.3)[:, :, None]), 8, 36).astype(np.uint8)
        slots = []
        for x, y, w, h, r, glow_bgr, core_bgr in boxes_cols:
            _draw_neon_glow_frame(bg, x, y, w, h, r, glow_bgr, core_bgr)
            m = _make_rounded_mask(w, h, r)
            slots.append((x, y, w, h, m[:, :, None].astype(np.uint16), (255 - m)[:, :, None].astype(np.uint16)))
        return bg, slots

    cyan_g, cyan_c = (235, 165, 50), (255, 225, 130)
    red_g, red_c = (65, 55, 235), (120, 115, 255)
    if is_landscape:
        cw = int(round(target_w * 0.41))
        ch = int(round(target_h * 0.64))
        cy = int(round(target_h * 0.09))
        sp_defs = [(int(target_w * 0.06), cy, cw, ch, 26, cyan_g, cyan_c), (target_w - int(target_w * 0.06) - cw, cy, cw, ch, 26, red_g, red_c)]
        sg_defs = [(int(target_w * 0.14), int(target_h * 0.08), int(target_w * 0.72), int(target_h * 0.68), 28, cyan_g, cyan_c)]
        y_split, y_single = int(round(target_h * 0.85)), int(round(target_h * 0.87))
    else:
        cw = int(round(target_w * 0.80))
        ch = int(round(target_h * 0.34))
        cx = (target_w - cw) // 2
        sp_defs = [(cx, int(target_h * 0.085), cw, ch, 28, cyan_g, cyan_c), (cx, int(target_h * 0.575), cw, ch, 28, red_g, red_c)]
        sg_defs = [(cx, int(target_h * 0.13), cw, int(round(target_h * 0.56)), 30, cyan_g, cyan_c)]
        y_split, y_single = target_h // 2, int(round(target_h * 0.79))

    split_bg, split_slots = _make_smoke_bg(sp_defs)
    single_bg, single_slots = _make_smoke_bg(sg_defs)
    sp_w, sp_h = sp_defs[0][2], sp_defs[0][3]
    sg_w, sg_h = sg_defs[0][2], sg_defs[0][3]

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        use_split, lx, ly, rx, ry, scx, scy, slo, shi = _resolve_frame_coords(mode, idx, split_tl, single_c)
        if use_split:
            out = split_bg.copy()
            xbl = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            xbr = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            _paste_card(out, _crop_box_around(frame, lx, ly, sp_w, sp_h, max_width_frac=0.50, x_bounds=xbl), split_slots[0])
            _paste_card(out, _crop_box_around(frame, rx, ry, sp_w, sp_h, max_width_frac=0.50, x_bounds=xbr), split_slots[1])
            return out
        out = single_bg.copy()
        _paste_card(out, _crop_box_around(frame, scx, scy, sg_w, sg_h, x_bounds=(slo, shi), anchor_y=0.36), single_slots[0])
        return out

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": y_split, "y_single": y_single}


def render_tilted_bento_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Deep Indigo Vignette + Slanted Polaroid Bento Cards."""
    fps, total_frames, split_tl, single_c, is_split_frames = _prepare_tracking_context(input_clip, mode)
    is_landscape = target_w > target_h

    yy, xx = np.mgrid[0:target_h, 0:target_w].astype(np.float32)
    rad = np.clip(np.hypot((xx - target_w * 0.5) / (target_w * 0.55), (yy - target_h * 0.5) / (target_h * 0.55)), 0.0, 1.3)
    deep_bg = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    deep_bg[:, :, 0] = np.clip(48.0 - 22.0 * rad, 14, 48).astype(np.uint8)
    deep_bg[:, :, 1] = np.clip(18.0 - 8.0 * rad, 8, 18).astype(np.uint8)
    deep_bg[:, :, 2] = np.clip(32.0 - 15.0 * rad, 12, 32).astype(np.uint8)

    if is_landscape:
        cw, ch = int(round(target_w * 0.37)), int(round(target_h * 0.60))
        sp_cfg = [(int(target_w * 0.27), int(target_h * 0.44), cw, ch, -3.5), (int(target_w * 0.73), int(target_h * 0.44), cw, ch, 3.5)]
        sg_cfg = [(target_w // 2, int(target_h * 0.45), int(target_w * 0.58), int(target_h * 0.65), -2.5)]
        y_split, y_single = int(round(target_h * 0.85)), int(round(target_h * 0.88))
    else:
        cw, ch = int(round(target_w * 0.60)), int(round(target_h * 0.37))
        sp_cfg = [(int(target_w * 0.38), int(target_h * 0.32), cw, ch, -4.0), (int(target_w * 0.62), int(target_h * 0.68), cw, ch, 4.0)]
        sg_cfg = [(target_w // 2, int(target_h * 0.43), int(target_w * 0.74), int(target_h * 0.56), -2.8)]
        y_split, y_single = target_h // 2, int(round(target_h * 0.80))

    def _prep_warp_slot(cx: int, cy: int, w: int, h: int, angle_deg: float) -> tuple:
        mask = _make_rounded_mask(w, h, 26)
        rim = cv2.subtract(_make_rounded_mask(w + 6, h + 6, 28), np.pad(mask, 3))
        m_mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle_deg, 1.0)
        m_mat[0, 2] += cx - w / 2.0
        m_mat[1, 2] += cy - h / 2.0
        w_mask = cv2.warpAffine(mask, m_mat, (target_w, target_h), flags=cv2.INTER_LINEAR)
        w_rim = cv2.warpAffine(rim, cv2.getRotationMatrix2D(((w + 6) / 2.0, (h + 6) / 2.0), angle_deg, 1.0) + np.array([[0, 0, cx - (w + 6) / 2.0], [0, 0, cy - (h + 6) / 2.0]], dtype=np.float64), (target_w, target_h))
        return w, h, m_mat, w_mask[:, :, None].astype(np.uint16), (255 - w_mask)[:, :, None].astype(np.uint16), w_rim

    sp_slots = [_prep_warp_slot(*cfg) for cfg in sp_cfg]
    sg_slots = [_prep_warp_slot(*cfg) for cfg in sg_cfg]

    def _blend_warped(canvas: np.ndarray, crop: np.ndarray, slot: tuple) -> None:
        _, _, m_mat, a_u16, inv_u16, w_rim = slot
        warped = cv2.warpAffine(crop, m_mat, (target_w, target_h), flags=cv2.INTER_LINEAR)
        canvas[:] = ((warped.astype(np.uint16) * a_u16 + canvas.astype(np.uint16) * inv_u16) // 255).astype(np.uint8)
        rm = w_rim > 90
        canvas[rm] = (225, 220, 232)

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        canvas = deep_bg.copy()
        use_split, lx, ly, rx, ry, scx, scy, slo, shi = _resolve_frame_coords(mode, idx, split_tl, single_c)
        if use_split:
            xbl = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            xbr = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            c1 = _crop_box_around(frame, lx, ly, sp_slots[0][0], sp_slots[0][1], max_width_frac=0.50, x_bounds=xbl)
            c2 = _crop_box_around(frame, rx, ry, sp_slots[1][0], sp_slots[1][1], max_width_frac=0.50, x_bounds=xbr)
            _blend_warped(canvas, c1, sp_slots[0])
            _blend_warped(canvas, c2, sp_slots[1])
            return canvas
        cs = _crop_box_around(frame, scx, scy, sg_slots[0][0], sg_slots[0][1], x_bounds=(slo, shi), anchor_y=0.36)
        _blend_warped(canvas, cs, sg_slots[0])
        return canvas

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": y_split, "y_single": y_single}


def render_reaction_pip_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Fullscreen Active Speaker + Top-Right Corner Rounded PiP Listener Box."""
    fps, total_frames = _probe_video_meta(input_clip)
    split_tl = _analyze_split_timeline(input_clip, total_frames) if mode in ("split", "fixed_split") else []
    active_c = _analyze_active_speaker_centers(input_clip, fps, total_frames)
    is_split_frames = [False] * max(total_frames, 1)

    pip_w = int(round(target_w * (0.24 if target_w > target_h else 0.31)))
    pip_h = int(round(pip_w * 0.92))
    pip_x = target_w - pip_w - max(28, int(round(target_w * 0.042)))
    pip_y = max(36, int(round(target_h * 0.045)))
    pip_mask = _make_rounded_mask(pip_w, pip_h, 24)
    pip_a = pip_mask[:, :, None].astype(np.uint16)
    pip_inv = (255 - pip_mask)[:, :, None].astype(np.uint16)
    b_mask = _make_rounded_mask(pip_w + 8, pip_h + 8, 26)
    ring_a = cv2.subtract(b_mask, np.pad(pip_mask, 4))[:, :, None].astype(np.uint16)
    ring_inv = 255 - ring_a

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        act_x = active_c[idx] if idx < len(active_c) else (active_c[-1] if active_c else 0.5)
        st = split_tl[idx] if (split_tl and idx < len(split_tl)) else None
        has_two = mode == "fixed_split" or (st is not None and st["mode"] == "split")
        if has_two:
            lx = 0.25 if mode == "fixed_split" else st["lx"]
            ly = 0.44 if mode == "fixed_split" else st["ly"]
            rx = 0.75 if mode == "fixed_split" else st["rx"]
            ry = 0.44 if mode == "fixed_split" else st["ry"]
            if abs(act_x - lx) <= abs(act_x - rx):
                main_c = _crop_box_around(frame, lx, ly, target_w, target_h, max_width_frac=0.50, x_bounds=(0.0, 0.50), anchor_y=0.38)
                pip_c = _crop_box_around(frame, rx, ry, pip_w, pip_h, max_width_frac=0.50, x_bounds=(0.50, 1.0), anchor_y=0.36)
            else:
                main_c = _crop_box_around(frame, rx, ry, target_w, target_h, max_width_frac=0.50, x_bounds=(0.50, 1.0), anchor_y=0.38)
                pip_c = _crop_box_around(frame, lx, ly, pip_w, pip_h, max_width_frac=0.50, x_bounds=(0.0, 0.50), anchor_y=0.36)
            roi = main_c[pip_y : pip_y + pip_h, pip_x : pip_x + pip_w]
            main_c[pip_y : pip_y + pip_h, pip_x : pip_x + pip_w] = (
                (pip_c.astype(np.uint16) * pip_a + roi.astype(np.uint16) * pip_inv) // 255
            ).astype(np.uint8)
            bx0, by0 = pip_x - 4, pip_y - 4
            broi = main_c[by0 : by0 + pip_h + 8, bx0 : bx0 + pip_w + 8].astype(np.uint16)
            main_c[by0 : by0 + pip_h + 8, bx0 : bx0 + pip_w + 8] = ((250 * ring_a + broi * ring_inv) // 255).astype(np.uint8)
            return main_c

        cx = st["cx"] if st else (act_x if mode == "single" else 0.5)
        cy = st["cy"] if st else 0.44
        return _crop_box_around(frame, cx, cy, target_w, target_h, anchor_y=0.40)

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": int(target_h * 0.78), "y_single": int(target_h * 0.78)}


def render_neon_seam_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
) -> tuple[Path, list[bool], float, dict]:
    """Render Fullscreen Split with Glowing Purple Divider + Floating Dark Neon Pill."""
    fps, total_frames, split_tl, single_c, is_split_frames = _prepare_tracking_context(input_clip, mode)
    is_landscape = target_w > target_h
    pw = min(880, int(round(target_w * 0.84)))
    ph = max(92, int(round(target_h * 0.068)))
    px = (target_w - pw) // 2
    py_split = (target_h - ph) // 2 if not is_landscape else int(round(target_h * 0.76))
    py_single = int(round(target_h * 0.74))
    p_mask = _make_rounded_mask(pw, ph, 22)
    p_a = (p_mask.astype(np.uint16) * 235 // 255)[:, :, None]
    p_inv = 255 - p_a
    p_border = cv2.subtract(_make_rounded_mask(pw + 4, ph + 4, 24), np.pad(p_mask, 2))[:, :, None].astype(np.uint16)

    def _draw_pill(canvas: np.ndarray, py: int, draw_seam: bool) -> None:
        if draw_seam and not is_landscape:
            sy = target_h // 2
            cv2.line(canvas, (0, sy), (target_w, sy), (240, 120, 185), 4, cv2.LINE_AA)
            cv2.line(canvas, (0, sy), (target_w, sy), (255, 220, 245), 2, cv2.LINE_AA)
        roi = canvas[py : py + ph, px : px + pw].astype(np.uint16)
        dark_fill = np.full((ph, pw, 3), (24, 18, 22), dtype=np.uint16)
        canvas[py : py + ph, px : px + pw] = ((dark_fill * p_a + roi * p_inv) // 255).astype(np.uint8)
        bx0, by0 = px - 2, py - 2
        broi = canvas[by0 : by0 + ph + 4, bx0 : bx0 + pw + 4].astype(np.uint16)
        purple_col = np.array([245, 110, 165], dtype=np.uint16)[None, None, :]
        canvas[by0 : by0 + ph + 4, bx0 : bx0 + pw + 4] = ((purple_col * p_border + broi * (255 - p_border)) // 255).astype(np.uint8)

    half_h = target_h // 2
    half_w = target_w // 2

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        use_split, lx, ly, rx, ry, scx, scy, slo, shi = _resolve_frame_coords(mode, idx, split_tl, single_c)
        if use_split:
            xbl = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            xbr = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
            if is_landscape:
                canvas[:, :half_w] = _crop_box_around(frame, lx, ly, half_w, target_h, max_width_frac=0.50, x_bounds=xbl)
                canvas[:, half_w:] = _crop_box_around(frame, rx, ry, target_w - half_w, target_h, max_width_frac=0.50, x_bounds=xbr)
            else:
                canvas[:half_h, :] = _crop_box_around(frame, lx, ly, target_w, half_h, max_width_frac=0.50, x_bounds=xbl)
                canvas[half_h:, :] = _crop_box_around(frame, rx, ry, target_w, target_h - half_h, max_width_frac=0.50, x_bounds=xbr)
            _draw_pill(canvas, py_split, True)
            return canvas
        canvas = _crop_box_around(frame, scx, scy, target_w, target_h, x_bounds=(slo, shi), anchor_y=0.38)
        _draw_pill(canvas, py_single, False)
        return canvas

    _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    return output_clip, is_split_frames, fps, {"y_split": py_split + ph // 2, "y_single": py_single + ph // 2}


def render_editorial_frame_layout(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    mode: str,
    style: str,
    hero_word: str = "",
    show_depth_intro: bool = False,
    assets_dir: Optional[Path] = None,
    has_top_hook: bool = True,
) -> tuple[Path, list[bool], float, dict]:
    """
    Unified renderer for:
    - matte_square: Pure black matte + centered rounded 1:1 square + end fade
    - cinema_shutter: 0.55s opening cinema shutter + wide 16:9/21:9 bar + mood grade
    - white_cutout: Pure black canvas + rounded white card + SelfieSegmentation cutout on left
    - hook_bar: Vertical portrait feathered seamlessly into black top/bottom hook bands
    Optional 2.2s Text-Behind-Speaker depth layer when show_depth_intro=True.
    """
    fps, total_frames, split_tl, single_c, is_split_frames = _prepare_tracking_context(input_clip, mode)
    is_landscape = target_w > target_h
    shutter_frames = max(1, int(round(fps * 0.55)))
    depth_frames = max(1, int(round(fps * 2.2))) if (show_depth_intro and hero_word.strip()) else 0
    fade_tail_frames = max(1, int(round(fps * 0.9)))

    need_seg = (style == "white_cutout") or (depth_frames > 0)
    seg_model = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=1) if need_seg else None
    prev_alpha: list[Optional[np.ndarray]] = [None]

    if style == "matte_square":
        sq = min(target_w - int(target_w * 0.08), target_h - int(target_h * 0.16)) if not is_landscape else int(target_h * 0.80)
        fw, fh = sq, sq
        fx, fy = (target_w - fw) // 2, (target_h - fh) // 2
        mask = _make_rounded_mask(fw, fh, 34)
        cap_y = fy + int(round(fh * 0.74))
    elif style == "cinema_shutter":
        fw = target_w if not is_landscape else int(target_w * 0.94)
        fh = max(320, int(round(fw * 0.56)))
        fx, fy = (target_w - fw) // 2, (target_h - fh) // 2
        mask = np.full((fh, fw), 255, dtype=np.uint8)
        cap_y = fy + fh - max(56, int(round(fh * 0.11)))
    elif style == "white_cutout":
        fw = int(round(target_w * 0.92))
        fh = int(round(fw * 0.62)) if not is_landscape else int(round(target_h * 0.78))
        fx, fy = (target_w - fw) // 2, (target_h - fh) // 2
        mask = _make_rounded_mask(fw, fh, 26)
        cap_y = fy + fh // 2
    else:  # hook_bar
        fw = target_w
        if is_landscape:
            fh = target_h
        else:
            fh = int(round(target_h * (0.76 if has_top_hook else 0.90)))
        fx, fy = 0, (target_h - fh) // 2
        mask = np.full((fh, fw), 255, dtype=np.uint8)
        # Feathered top & bottom edge alpha fade (subtle so chin/forehead stay crisp)
        feather_px = max(24, int(round(fh * 0.05)))
        if not is_landscape:
            ramp = np.linspace(0.0, 255.0, feather_px, dtype=np.float32)[:, None]
            mask[:feather_px, :] = ramp.astype(np.uint8)
            mask[-feather_px:, :] = ramp[::-1].astype(np.uint8)
        cap_y = min(fy + fh - int(round(fh * 0.12)), int(round(target_h * 0.80)))

    a_u16 = mask[:, :, None].astype(np.uint16)
    depth_rgba = _render_depth_title_layer(fw, fh, hero_word, int(round(fh * 0.25)), assets_dir=assets_dir) if depth_frames > 0 else None
    white_card_bg = np.full((fh, fw, 3), 255, dtype=np.uint8)
    left_card_w = int(round(fw * 0.62))

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        canvas = np.zeros((target_h, target_w, 3), dtype=np.uint8)
        use_split, lx, ly, rx, ry, scx, scy, slo, shi = _resolve_frame_coords(mode, idx, split_tl, single_c)
        if use_split and not is_landscape and style in ("matte_square", "hook_bar"):
            hh = fh // 2
            xbl = (0.0, 0.50) if mode == "fixed_split" else (0.0, 0.495)
            xbr = (0.50, 1.0) if mode == "fixed_split" else (0.505, 1.0)
            inner = np.zeros((fh, fw, 3), dtype=np.uint8)
            inner[:hh, :] = _crop_box_around(frame, lx, ly, fw, hh, max_width_frac=0.50, x_bounds=xbl, anchor_y=0.46)
            inner[hh:, :] = _crop_box_around(frame, rx, ry, fw, fh - hh, max_width_frac=0.50, x_bounds=xbr, anchor_y=0.46)
            inner[max(0, hh - 2) : min(fh, hh + 2), :] = (10, 10, 14)
        elif style == "white_cutout":
            subj_w = left_card_w
            subj = _crop_box_around(frame, scx, scy, subj_w, fh, x_bounds=(slo, shi), anchor_y=0.36)
            fg_a, prev_alpha[0] = _extract_person_alpha_ema(seg_model, subj, prev_alpha[0])
            inner = white_card_bg.copy()
            fa = fg_a[:, :, None]
            inner[:, :subj_w] = np.clip(subj.astype(np.float32) * fa + 255.0 * (1.0 - fa), 0, 255).astype(np.uint8)
        else:
            inner = _crop_box_around(frame, scx, scy, fw, fh, x_bounds=(slo, shi), anchor_y=0.38)

        if style in ("matte_square", "cinema_shutter", "hook_bar"):
            inner = _apply_cinema_lut(inner, "moody")

        # Text-Behind-Speaker depth compositing during intro 2.2s
        if depth_rgba is not None and idx < depth_frames and seg_model is not None and style != "white_cutout":
            fg_a, prev_alpha[0] = _extract_person_alpha_ema(seg_model, inner, prev_alpha[0])
            behind = inner.copy()
            _alpha_composite_rgba(behind, depth_rgba, 0, 0)
            fa = fg_a[:, :, None]
            inner = np.clip(inner.astype(np.float32) * fa + behind.astype(np.float32) * (1.0 - fa), 0, 255).astype(np.uint8)

        # Rounded / Feathered composite onto black matte
        canvas[fy : fy + fh, fx : fx + fw] = ((inner.astype(np.uint16) * a_u16) // 255).astype(np.uint8)

        # 0.55s opening cinema shutter reveal
        if style == "cinema_shutter" and idx < shutter_frames:
            prog = (idx + 1) / shutter_frames
            open_h = int(round(fh * 0.5 * prog))
            mid_y = fy + fh // 2
            canvas[fy : max(fy, mid_y - open_h), :] = 0
            canvas[min(fy + fh, mid_y + open_h) : fy + fh, :] = 0

        # Fade cleanly to pure black for the final ~0.85s quote outro window
        black_hold = max(1, int(round(fps * 0.85)))
        fade_ramp = max(1, int(round(fps * 0.45)))
        if style in ("matte_square", "cinema_shutter", "white_cutout") and total_frames > (black_hold + fade_ramp) * 2:
            rem = total_frames - 1 - idx
            if rem < black_hold:
                canvas[:] = 0
            elif rem < black_hold + fade_ramp:
                scale = max(0.0, (rem - black_hold) / float(fade_ramp))
                canvas = (canvas.astype(np.float32) * scale).astype(np.uint8)

        return canvas

    try:
        _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
    finally:
        if seg_model is not None:
            seg_model.close()

    top_hdr_y = int(round(target_h * 0.085)) if style == "hook_bar" else max(48, fy // 2)
    cap_x = (fx + int(round(fw * 0.78))) if style == "white_cutout" else (target_w // 2)
    y_split_val = (fy + fh // 2) if (not is_landscape and style in ("matte_square", "hook_bar")) else cap_y
    return output_clip, is_split_frames, fps, {
        "y_split": y_split_val,
        "y_single": cap_y,
        "cap_x": cap_x,
        "callout_top_y": max(90, fy - 120) if style == "cinema_shutter" else int(round(target_h * 0.19)),
        "top_hdr_pos": (target_w // 2, top_hdr_y),
        "footer_pos": (target_w // 2, min(target_h - 45, fy + fh + max(32, (target_h - fy - fh) // 3))),
    }


def apply_universal_frame_effects(
    input_clip: Path,
    output_clip: Path,
    target_w: int,
    target_h: int,
    reveal: str = "none",
    corner_radius: int = 0,
    color_grade: str = "natural",
    vfx: str = "none",
    border: str = "none",
    pattern_interrupt: bool = True,
    clean_logos: str = "smart_zoom",
    no_black_intro: bool = True,
) -> Path:
    """
    Universal post-reframe filter applicable to ANY aspect ratio and layout style:
    - color_grade: 'natural', 'moody', 'vintage', 'noir', 'warm', 'cool', 'vivid'
    - corner_radius: 0..80 px rounded mask over pure black matte (scaled proportionally to target_w)
    - reveal: 'none', 'shutter', 'slide', 'zoom_in', 'blur_in', 'iris' ('fade' runs in FFmpeg)
    - vfx: 'none', 'vignette', 'grain', 'cinema_fx', 'ken_burns', 'beat_flash', 'scanlines'
    - border: 'none', 'white', 'gold', 'neon'
    - pattern_interrupt: subtle zoom jump-cuts every 2.5s anchored at eyes (y=0.34)
    - clean_logos: 'off', 'smart_zoom', or 'blur_zones' (corner sponsor logos & bottom promo banners)
    - no_black_intro: guarantees Frame 0 is brightly visible (remaps black-cover reveals to zoom_in)
    """
    if no_black_intro and reveal in ("shutter", "fade", "iris"):
        reveal = "zoom_in"

    need_python_pass = (
        (color_grade != "natural")
        or (corner_radius > 0)
        or (reveal not in ("none", "fade"))
        or (vfx != "none")
        or (border != "none")
        or pattern_interrupt
        or (clean_logos == "blur_zones")
    )
    if not need_python_pass:
        return input_clip

    fps, total_frames = _probe_video_meta(input_clip)
    sf = min(target_w, target_h) / 1080.0
    rad = max(0, int(round(corner_radius * sf))) if corner_radius > 0 else 0
    rad = min(rad, min(target_w, target_h) // 4)
    corner_a = _make_rounded_mask(target_w, target_h, rad)[:, :, None].astype(np.uint16) if rad >= 4 else None

    vig_mask: Optional[np.ndarray] = None
    if vfx in ("vignette", "cinema_fx"):
        yy = np.linspace(-1.0, 1.0, target_h, dtype=np.float32)[:, None]
        xx = np.linspace(-1.0, 1.0, target_w, dtype=np.float32)[None, :]
        dist2 = xx * xx + yy * yy
        vig_mask = np.clip(1.05 - 0.36 * dist2, 0.38, 1.0)[:, :, None]

    border_overlay: Optional[tuple[np.ndarray, np.ndarray]] = None
    if border in ("white", "gold", "neon"):
        thick = max(3, int(round(5 * sf)))
        b_rad = rad if rad >= 4 else 2
        outer_m = _make_rounded_mask(target_w, target_h, b_rad)
        inner_m = np.zeros_like(outer_m)
        if target_w > 2 * thick and target_h > 2 * thick:
            inner_sub = _make_rounded_mask(target_w - 2 * thick, target_h - 2 * thick, max(0, b_rad - thick))
            inner_m[thick : target_h - thick, thick : target_w - thick] = inner_sub
        ring_a = np.clip(outer_m.astype(np.int16) - inner_m.astype(np.int16), 0, 255).astype(np.uint16)[:, :, None]
        b_col = {
            "white": (248, 248, 252),
            "gold": (68, 204, 250),
            "neon": (238, 211, 34),
        }[border]
        col_img = np.empty((target_h, target_w, 3), dtype=np.uint16)
        col_img[:, :, 0] = b_col[0]
        col_img[:, :, 1] = b_col[1]
        col_img[:, :, 2] = b_col[2]
        border_overlay = (col_img, ring_a)

    iris_dist: Optional[np.ndarray] = None
    if reveal == "iris":
        yy = (np.arange(target_h, dtype=np.float32)[:, None] - target_h * 0.5)
        xx = (np.arange(target_w, dtype=np.float32)[None, :] - target_w * 0.5)
        iris_dist = np.sqrt(xx * xx + yy * yy)
    iris_max_r = float(np.hypot(target_w * 0.5, target_h * 0.5))

    rng = np.random.default_rng(42)
    shutter_frames = max(1, int(round(fps * 0.55)))
    slide_frames = max(1, int(round(fps * 0.45)))
    zoom_frames = max(1, int(round(fps * 0.45)))
    blur_frames = max(1, int(round(fps * 0.50)))
    iris_frames = max(1, int(round(fps * 0.55)))
    flash_frames = max(1, int(round(fps * 0.22)))

    pi_scales = (1.00, 1.075, 1.03, 1.095, 1.015, 1.065)
    pi_period_frames = max(12, int(round(fps * 2.5)))
    pi_ease_frames = max(3, int(round(fps * 0.16)))

    def _zoom_frame(img_bgr: np.ndarray, factor: float, focus_y: float = 0.34) -> np.ndarray:
        if factor <= 1.001:
            return img_bgr
        cw = max(16, int(round(target_w / factor)))
        ch = max(16, int(round(target_h / factor)))
        x0 = (target_w - cw) // 2
        y0 = max(0, min(target_h - ch, int(round(target_h * focus_y - ch * focus_y))))
        return cv2.resize(img_bgr[y0 : y0 + ch, x0 : x0 + cw], (target_w, target_h), interpolation=cv2.INTER_LINEAR)

    def _blur_logo_zones(img_bgr: np.ndarray) -> np.ndarray:
        out_z = img_bgr.copy()
        # Top-left & top-right corner sponsor logo patches + bottom promo banner bar
        zones = [
            (0, 0, int(target_w * 0.24), int(target_h * 0.10)),
            (int(target_w * 0.72), 0, target_w, int(target_h * 0.10)),
            (int(target_w * 0.08), int(target_h * 0.89), int(target_w * 0.92), target_h),
        ]
        k = max(15, int(round(27 * sf)) | 1)
        for zx1, zy1, zx2, zy2 in zones:
            if zx2 - zx1 >= 8 and zy2 - zy1 >= 8:
                out_z[zy1:zy2, zx1:zx2] = cv2.GaussianBlur(out_z[zy1:zy2, zx1:zx2], (k, k), 0)
        return out_z

    def _build(frame: np.ndarray, idx: int) -> np.ndarray:
        out = frame
        if clean_logos == "blur_zones":
            out = _blur_logo_zones(out)

        z_scale = 1.0
        if pattern_interrupt and idx >= zoom_frames:
            seg = idx // pi_period_frames
            in_seg = idx % pi_period_frames
            prev_z = pi_scales[(seg - 1) % len(pi_scales)] if seg > 0 else 1.0
            cur_z = pi_scales[seg % len(pi_scales)]
            if in_seg < pi_ease_frames and seg > 0:
                p = in_seg / float(pi_ease_frames)
                u = p * p * (3.0 - 2.0 * p)
                z_scale *= prev_z + (cur_z - prev_z) * u
            else:
                z_scale *= cur_z
        if vfx == "ken_burns" and total_frames > 1:
            t_prog = min(1.0, idx / float(total_frames - 1))
            z_scale *= 1.0 + 0.09 * t_prog
        if reveal == "zoom_in" and idx < zoom_frames:
            prog = idx / float(max(1, zoom_frames - 1))
            u = 1.0 - (1.0 - prog) ** 3
            z_scale *= 1.24 - 0.24 * u
        if z_scale > 1.002:
            out = _zoom_frame(out, z_scale, focus_y=0.34)

        if reveal == "blur_in" and idx < blur_frames:
            prog = idx / float(max(1, blur_frames - 1))
            k = int(round(29 * (1.0 - prog))) | 1
            if k >= 3:
                out = cv2.GaussianBlur(out, (k, k), 0)

        if color_grade != "natural":
            out = _apply_cinema_lut(out, color_grade)

        if vig_mask is not None:
            out = np.clip(out.astype(np.float32) * vig_mask, 0, 255).astype(np.uint8)
        if vfx in ("grain", "cinema_fx"):
            noise = rng.integers(-11, 12, size=(target_h // 2, target_w // 2, 1), dtype=np.int16)
            noise_up = cv2.resize(noise.astype(np.float32), (target_w, target_h), interpolation=cv2.INTER_NEAREST)[:, :, None]
            out = np.clip(out.astype(np.float32) + noise_up, 0, 255).astype(np.uint8)
        elif vfx == "scanlines":
            if out is frame:
                out = frame.copy()
            out[::3, :, :] = (out[::3, :, :].astype(np.float32) * 0.72).astype(np.uint8)
        elif vfx == "beat_flash" and idx < flash_frames:
            prog = idx / float(max(1, flash_frames - 1))
            boost = int(round(85 * ((1.0 - prog) ** 2)))
            if boost > 0:
                out = np.clip(out.astype(np.int16) + boost, 0, 255).astype(np.uint8)

        if corner_a is not None:
            out = ((out.astype(np.uint16) * corner_a) // 255).astype(np.uint8)
        if border_overlay is not None:
            b_col_img, b_ring_a = border_overlay
            out = ((b_col_img * b_ring_a + out.astype(np.uint16) * (255 - b_ring_a)) // 255).astype(np.uint8)

        if reveal == "shutter" and idx < shutter_frames:
            prog = idx / float(max(1, shutter_frames - 1))
            u = prog * prog * (3.0 - 2.0 * prog)
            open_h = max(3, int(round(target_h * 0.5 * u)))
            mid_y = target_h // 2
            if out is frame:
                out = frame.copy()
            out[: max(0, mid_y - open_h), :] = 0
            out[min(target_h, mid_y + open_h) :, :] = 0
        elif reveal == "slide" and idx < slide_frames:
            prog = idx / float(max(1, slide_frames - 1))
            u = 1.0 - (1.0 - prog) ** 3
            shift_y = int(round(target_h * 0.35 * (1.0 - u)))
            if shift_y > 0:
                slid = np.zeros_like(out)
                slid[shift_y:target_h, :] = out[: target_h - shift_y, :]
                out = slid
        elif reveal == "iris" and idx < iris_frames and iris_dist is not None:
            prog = idx / float(max(1, iris_frames - 1))
            r_cur = max(18.0, iris_max_r * (prog * prog * (3.0 - 2.0 * prog)))
            if out is frame:
                out = frame.copy()
            out[iris_dist > r_cur] = 0
        return out

    return _pipe_frames_to_ffmpeg(input_clip, output_clip, target_w, target_h, fps, _build)
