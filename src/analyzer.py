"""Gemini Flash viral-clip detector, timestamp snapper, and metadata.txt generator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import requests

from src.config import Settings
from src.transcriber import TranscriptResult


@dataclass
class ViralClip:
    index: int
    start_sec: float
    end_sec: float
    score: float
    hook_overlay: str
    title: str
    description: str
    hashtags: list[str]
    filename: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)


def _fmt_hhmmss(sec: float) -> str:
    sec_i = int(round(sec))
    h, rem = divmod(sec_i, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _slugify(text: str, max_len: int = 36) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", text.lower()).strip("_")
    return slug[:max_len].strip("_") or "viral_clip"


def _snap_timestamps(
    raw_start: float,
    raw_end: float,
    transcript: TranscriptResult,
    video_duration: float,
) -> tuple[float, float]:
    """Snap AI timestamps to nearest transcript segment boundary so words aren't cut."""
    segs = transcript.segments
    if not segs:
        return max(0.0, raw_start), min(video_duration, raw_end)

    best_start = min(segs, key=lambda s: abs(s.start - raw_start))
    snapped_start = best_start.start if abs(best_start.start - raw_start) <= 3.5 else raw_start

    best_end = min(segs, key=lambda s: abs(s.end - raw_end))
    snapped_end = best_end.end if abs(best_end.end - raw_end) <= 3.5 else raw_end

    snapped_start = max(0.0, snapped_start - 0.15)
    snapped_end = min(video_duration, snapped_end + 0.25)
    return snapped_start, snapped_end


def _remove_overlaps(clips: list[ViralClip]) -> list[ViralClip]:
    """Keep highest-scoring non-overlapping clips."""
    ordered = sorted(clips, key=lambda c: c.score, reverse=True)
    kept: list[ViralClip] = []
    for cand in ordered:
        overlaps = False
        for existing in kept:
            inter_start = max(cand.start_sec, existing.start_sec)
            inter_end = min(cand.end_sec, existing.end_sec)
            if inter_end > inter_start:
                inter_len = inter_end - inter_start
                min_len = min(cand.duration, existing.duration)
                if min_len > 0 and (inter_len / min_len) > 0.20:
                    overlaps = True
                    break
        if not overlaps:
            kept.append(cand)
    return kept


def find_viral_clips(
    transcript: TranscriptResult,
    video_duration: float,
    settings: Settings,
    caption_mode: str,
) -> list[ViralClip]:
    """Analyze full transcript with Gemini Flash and return self-contained viral Shorts."""
    lines = [
        f"[{seg.start:.1f} - {seg.end:.1f}] {seg.text}"
        for seg in transcript.segments
        if seg.text.strip()
    ]
    transcript_block = "\n".join(lines)

    lang_hint = (
        "Write hook_overlay, title, and description in natural Hinglish or English matching the speaker."
        if caption_mode == "hinglish"
        else "Write hook_overlay, title, and description in punchy English."
    )

    prompt = f"""You are a senior YouTube Shorts & Instagram Reels editor.
Analyze the full timestamped transcript below (total duration: {video_duration:.1f} seconds).

TASK:
Find up to {settings.max_clips} of the MOST viral, self-contained clips.
If there are fewer than {settings.max_clips} genuinely strong clips, return FEWER—never include boring filler.

STRICT CLIP QUALITY RULES:
1. Every clip MUST be between {settings.min_clip_sec} and {settings.max_clip_sec} seconds long.
2. Every clip MUST make complete sense on its own to a cold viewer (clear context, full story/point, strong payoff or punchline—NEVER cut off mid-thought).
3. Start every clip on a strong hook sentence (curiosity, bold claim, contrarian take, emotional peak, or surprising fact). Avoid starting with "Yeah so...", "And like...".
4. Do NOT pick overlapping time ranges.
5. Only include clips scoring >= 7.0 out of 10.
6. {lang_hint}

Return ONLY valid JSON matching this exact schema:
{{
  "clips": [
    {{
      "start_sec": 124.5,
      "end_sec": 176.0,
      "score": 9.2,
      "hook_overlay": "Max 7 words punchy top banner hook",
      "title": "Catchy Shorts/Reels title (max 70 chars)",
      "description": "2-3 engaging lines summarizing the value/story for post caption",
      "hashtags": ["#podcast", "#mindset", "#shorts", "#viral"]
    }}
  ]
}}

TRANSCRIPT:
{transcript_block}
"""

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{settings.gemini_model}:generateContent?key={settings.gemini_api_key}"
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
        },
    }

    resp = requests.post(url, json=payload, timeout=180)
    if not resp.ok:
        raise RuntimeError(f"Gemini API error ({resp.status_code}): {resp.text[:500]}")

    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    parsed = json.loads(raw_text)
    raw_clips = parsed.get("clips", [])

    validated: list[ViralClip] = []
    for item in raw_clips:
        s = float(item["start_sec"])
        e = float(item["end_sec"])
        s_snap, e_snap = _snap_timestamps(s, e, transcript, video_duration)
        dur = e_snap - s_snap
        if dur < max(15.0, settings.min_clip_sec - 8) or dur > settings.max_clip_sec + 15:
            continue

        title = str(item.get("title", "Viral Short")).strip()
        hook = str(item.get("hook_overlay", title)).strip()
        desc = str(item.get("description", "")).strip()
        tags = [str(t).strip() for t in item.get("hashtags", []) if str(t).strip()]
        tags = [t if t.startswith("#") else f"#{t}" for t in tags]

        validated.append(
            ViralClip(
                index=0,
                start_sec=s_snap,
                end_sec=e_snap,
                score=float(item.get("score", 8.0)),
                hook_overlay=hook,
                title=title,
                description=desc,
                hashtags=tags,
            )
        )

    final_clips = _remove_overlaps(validated)[: settings.max_clips]
    for i, clip in enumerate(final_clips, start=1):
        clip.index = i
        clip.filename = f"short_{i:02d}_{_slugify(clip.title)}.mp4"

    return final_clips


def write_metadata_file(clips: list[ViralClip], source_video_name: str, dest_path: Path) -> Path:
    """Save ready-to-copy titles, hooks, descriptions, and hashtags for every Short."""
    lines = [
        f"SOURCE VIDEO: {source_video_name}",
        f"TOTAL SHORTS GENERATED: {len(clips)}",
        "=" * 60,
        "",
    ]
    for c in clips:
        lines.extend(
            [
                f"=== SHORT {c.index} ===",
                f"File: {c.filename}",
                f"Viral Score: {c.score:.1f}/10",
                f"Duration: {int(round(c.duration))}s ({_fmt_hhmmss(c.start_sec)} -> {_fmt_hhmmss(c.end_sec)})",
                f"Hook Overlay: {c.hook_overlay}",
                f"Title / Name: {c.title}",
                f"Description: {c.description}",
                f"Hashtags: {' '.join(c.hashtags)}",
                "",
            ]
        )

    dest_path.write_text("\n".join(lines), encoding="utf-8")
    return dest_path
