"""Gemini Flash viral-clip detector, timestamp snapper, and metadata.txt generator."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests

from src.config import Settings
from src.transcriber import TranscriptResult

GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"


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
    """Snap AI timestamps to nearest sentence/word boundary so clips neither cut mid-word nor leak prior sentences."""
    segs = transcript.segments
    if not segs:
        return max(0.0, raw_start), min(video_duration, raw_end)

    all_words = [w for s in segs for w in s.words]
    if all_words:
        # Prefer words right after sentence-ending punctuation near raw_start
        candidates = [w for w in all_words if abs(w.start - raw_start) <= 3.0]
        if candidates:
            sentence_starts = [
                candidates[i]
                for i in range(1, len(candidates))
                if candidates[i - 1].word.rstrip().endswith((".", "?", "!"))
                or (candidates[i].start - candidates[i - 1].end) >= 0.25
            ]
            pool = sentence_starts or candidates
            best_w = min(pool, key=lambda w: abs(w.start - raw_start))
            idx_w = all_words.index(best_w)
            prev_end = all_words[idx_w - 1].end if idx_w > 0 else 0.0
            snapped_start = max(prev_end + 0.02, best_w.start - 0.18)
        else:
            snapped_start = max(0.0, raw_start - 0.18)

        end_cands = [w for w in all_words if abs(w.end - raw_end) <= 3.0]
        if end_cands:
            sentence_ends = [w for w in end_cands if w.word.rstrip().endswith((".", "?", "!"))]
            pool_e = sentence_ends or end_cands
            best_e = min(pool_e, key=lambda w: abs(w.end - raw_end))
            snapped_end = min(video_duration, best_e.end + 0.25)
        else:
            snapped_end = min(video_duration, raw_end + 0.25)
        return max(0.0, snapped_start), min(video_duration, snapped_end)

    best_start = min(segs, key=lambda s: abs(s.start - raw_start))
    snapped_start = best_start.start if abs(best_start.start - raw_start) <= 3.5 else raw_start

    best_end = min(segs, key=lambda s: abs(s.end - raw_end))
    snapped_end = best_end.end if abs(best_end.end - raw_end) <= 3.5 else raw_end

    snapped_start = max(0.0, snapped_start - 0.25)
    snapped_end = min(video_duration, snapped_end + 0.30)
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


def _build_clip_prompt(
    transcript_block: str,
    total_duration: float,
    max_clips: int,
    min_clip_sec: int,
    max_clip_sec: int,
    caption_mode: str,
) -> str:
    lang_hint = (
        "Write hook_overlay, title, and description in natural Hinglish or English matching the speaker."
        if caption_mode == "hinglish"
        else "Write hook_overlay, title, and description in punchy English."
    )
    return f"""You are a senior YouTube Shorts & Instagram Reels editor.
Analyze the timestamped transcript below (video duration: {total_duration:.1f} seconds).

TASK:
Find up to {max_clips} of the MOST viral, self-contained clips.
If there are fewer than {max_clips} genuinely strong clips, return FEWER—never include boring filler.

STRICT CLIP QUALITY RULES:
1. Every clip MUST be between {min_clip_sec} and {max_clip_sec} seconds long.
2. Every clip MUST make complete sense on its own to a cold viewer (clear context, full story/point, strong payoff or punchline—NEVER cut off mid-thought).
3. Start every clip on a strong hook sentence (curiosity, bold claim, contrarian take, emotional peak, or surprising fact). Avoid starting with "Yeah so...", "And like...".
4. End every clip cleanly on a strong closing statement or punchline BEFORE the speaker transitions to a new topic or asks a new follow-up question (never leave a trailing unanswered question at the end).
5. Do NOT pick overlapping time ranges.
6. Only include clips scoring >= 7.0 out of 10.
7. {lang_hint}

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


def _call_gemini_json(prompt: str, settings: Settings, attempts: int = 3) -> Optional[dict]:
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
    last_err = ""
    for attempt in range(1, attempts + 1):
        try:
            resp = requests.post(url, json=payload, timeout=120)
            if resp.ok:
                raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(raw_text)
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
            print(f"[analyzer] Gemini transient error ({resp.status_code}), attempt {attempt}/{attempts}")
        except (requests.RequestException, KeyError, json.JSONDecodeError) as exc:
            last_err = str(exc)
            print(f"[analyzer] Gemini request exception (attempt {attempt}/{attempts}): {exc}")
        if attempt < attempts:
            time.sleep(attempt * 3)
    print(f"[analyzer] Gemini unavailable after {attempts} tries ({last_err}); falling back to Groq LLM...")
    return None


def _call_groq_json(prompt: str, settings: Settings) -> dict:
    groq_model = os.getenv("GROQ_LLM_MODEL", "llama-3.3-70b-versatile").strip()
    headers = {
        "Authorization": f"Bearer {settings.groq_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": groq_model,
        "messages": [
            {"role": "system", "content": "You return only valid JSON matching the requested schema."},
            {"role": "user", "content": prompt},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.3,
    }
    for attempt in range(1, 4):
        resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=120)
        if resp.ok:
            content = resp.json()["choices"][0]["message"]["content"]
            return json.loads(content)
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
            time.sleep(attempt * 4)
            continue
        raise RuntimeError(f"Groq LLM fallback error ({resp.status_code}): {resp.text[:400]}")
    raise RuntimeError("Groq LLM fallback failed after retries.")


def find_viral_clips(
    transcript: TranscriptResult,
    video_duration: float,
    settings: Settings,
    caption_mode: str,
) -> list[ViralClip]:
    """Analyze full transcript with Gemini Flash (with retry + Groq LLM fallback) for viral Shorts."""
    lines = [
        f"[{seg.start:.1f} - {seg.end:.1f}] {seg.text}"
        for seg in transcript.segments
        if seg.text.strip()
    ]
    transcript_block = "\n".join(lines)
    prompt = _build_clip_prompt(
        transcript_block,
        video_duration,
        settings.max_clips,
        settings.min_clip_sec,
        settings.max_clip_sec,
        caption_mode,
    )

    parsed = _call_gemini_json(prompt, settings, attempts=3)
    raw_clips: list[dict] = []
    if parsed is not None:
        raw_clips = parsed.get("clips", [])
    else:
        # Chunk transcript for Groq free-tier payload/TPM safety (~18k chars per chunk)
        chunks: list[list[str]] = []
        cur: list[str] = []
        cur_len = 0
        for ln in lines:
            if cur and (cur_len + len(ln) > 18000):
                chunks.append(cur)
                cur = []
                cur_len = 0
            cur.append(ln)
            cur_len += len(ln) + 1
        if cur:
            chunks.append(cur)

        per_chunk_max = max(3, (settings.max_clips + len(chunks) - 1) // len(chunks))
        for idx_c, ch in enumerate(chunks, start=1):
            print(f"[analyzer] Running Groq LLM fallback chunk {idx_c}/{len(chunks)}...")
            c_prompt = _build_clip_prompt(
                "\n".join(ch),
                video_duration,
                per_chunk_max,
                settings.min_clip_sec,
                settings.max_clip_sec,
                caption_mode,
            )
            c_parsed = _call_groq_json(c_prompt, settings)
            raw_clips.extend(c_parsed.get("clips", []))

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
