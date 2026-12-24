"""Gemini Flash viral-clip detector, timestamp snapper, and metadata.txt generator."""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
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
    power_words: list[str] = field(default_factory=list)
    callout_pairs: list[str] = field(default_factory=list)
    punchline_quote: str = ""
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


_SENTENCE_END_CHARS = (".", "?", "!", "।")


def _snap_timestamps(
    raw_start: float,
    raw_end: float,
    transcript: TranscriptResult,
    video_duration: float,
) -> tuple[float, float]:
    """Snap AI timestamps to sentence boundaries so clips never begin mid-sentence or cut off mid-thought."""
    segs = transcript.segments
    if not segs:
        return max(0.0, raw_start), min(video_duration, raw_end)

    # 1. Resolve start at segment level first (segments carry true punctuation; word tokens often omit it)
    start_seg_cands = [i for i, s in enumerate(segs) if abs(s.start - raw_start) <= 4.5]
    if start_seg_cands:
        sent_seg_cands = [
            i
            for i in start_seg_cands
            if i == 0
            or segs[i - 1].text.rstrip().endswith(_SENTENCE_END_CHARS)
            or (segs[i].start - segs[i - 1].end) >= 0.75
        ]
        best_s_idx = min(sent_seg_cands or start_seg_cands, key=lambda i: abs(segs[i].start - raw_start))
        # Walk back up to 2 short segments if the segment before wasn't a completed sentence
        back_steps = 0
        while (
            best_s_idx > 0
            and back_steps < 2
            and not segs[best_s_idx - 1].text.rstrip().endswith(_SENTENCE_END_CHARS)
            and (segs[best_s_idx].start - segs[best_s_idx - 1].end) < 0.75
            and (segs[best_s_idx].start - segs[best_s_idx - 1].start) <= 6.0
        ):
            best_s_idx -= 1
            back_steps += 1
        target_start = segs[best_s_idx].start
    else:
        target_start = raw_start

    # 2. Resolve end at segment level, preferring completed punctuation
    end_seg_cands = [i for i, s in enumerate(segs) if abs(s.end - raw_end) <= 4.5]
    if end_seg_cands:
        sent_end_cands = [i for i in end_seg_cands if segs[i].text.rstrip().endswith(_SENTENCE_END_CHARS)]
        best_e_idx = min(sent_end_cands or end_seg_cands, key=lambda i: abs(segs[i].end - raw_end))
        if (
            not segs[best_e_idx].text.rstrip().endswith(_SENTENCE_END_CHARS)
            and best_e_idx + 1 < len(segs)
            and (segs[best_e_idx + 1].end - segs[best_e_idx].end) <= 4.5
        ):
            best_e_idx += 1
        target_end = segs[best_e_idx].end
    else:
        target_end = raw_end

    # 3. Refine sub-second padding via word timestamps (true punctuation / real >=0.75s pause only)
    all_words = [w for s in segs for w in s.words]
    if all_words:
        candidates = [w for w in all_words if abs(w.start - target_start) <= 2.5]
        if candidates:
            sentence_starts = [
                candidates[i]
                for i in range(1, len(candidates))
                if candidates[i - 1].word.rstrip().endswith(_SENTENCE_END_CHARS)
                or (candidates[i].start - candidates[i - 1].end) >= 0.75
            ]
            pool = sentence_starts or candidates
            best_w = min(pool, key=lambda w: abs(w.start - target_start))
            idx_w = all_words.index(best_w)
            prev_end = all_words[idx_w - 1].end if idx_w > 0 else 0.0
            snapped_start = max(prev_end + 0.02, best_w.start - 0.18)
        else:
            snapped_start = max(0.0, target_start - 0.18)

        end_cands = [w for w in all_words if abs(w.end - target_end) <= 2.5]
        if end_cands:
            sentence_ends = [w for w in end_cands if w.word.rstrip().endswith(_SENTENCE_END_CHARS)]
            pool_e = sentence_ends or end_cands
            best_e = min(pool_e, key=lambda w: abs(w.end - target_end))
            snapped_end = min(video_duration, best_e.end + 0.12)
        else:
            snapped_end = min(video_duration, target_end + 0.12)
        return max(0.0, snapped_start), min(video_duration, snapped_end)

    return max(0.0, target_start - 0.18), min(video_duration, target_end + 0.12)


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
    topic_focus: str = "",
) -> str:
    lang_hint = (
        "Write hook_overlay, title, and description in natural Hinglish or English matching the speaker."
        if caption_mode == "hinglish"
        else "Write hook_overlay, title, and description in punchy English."
    )
    focus_line = f"\n8. CREATOR PRIORITY FOCUS: Prioritize moments specifically matching this instruction: {topic_focus}" if topic_focus.strip() else ""
    return f"""You are a senior YouTube Shorts & Instagram Reels editor.
Analyze the timestamped transcript window below (full video duration: {total_duration:.1f} seconds).

TASK:
Find up to {max_clips} of the MOST viral, completely self-contained clips from this section.
If there are fewer than {max_clips} genuinely strong clips, return FEWER (even 0 if weak)—never include filler or confusing fragments.

STRICT VIRAL RETENTION, OPEN-LOOP & PAYOFF RULES:
1. Every clip MUST be between {min_clip_sec} and {max_clip_sec} seconds long.
2. FIRST 2 SECONDS HOOK + OPEN LOOP:
   - Never begin mid-sentence or with vague pronouns ("Because of that...", "Hai to us...", "And then...", "Yeah so...").
   - Start immediately on a crystal-clear topic, bold question, or shocking claim so a viewer understands WHAT this video is about in under 2 seconds!
   - CREATE AN OPEN LOOP at the start: raise an intriguing question or stakes, and NEVER spoil or reveal the final answer in the first half/middle of the clip.
3. STRONG PAYOFF + SEAMLESS LOOP ENDING:
   - The final 15-20% MUST deliver the exact payoff / answer / punchline promised by the opening hook.
   - End tightly on that high-impact final sentence (no rambling outro, no "yaar", no weak trailing pause) — ideally with a rhythmic final line that loops smoothly back into the first line when replayed.
4. PUNCHLINE BEAT: Identify the exact 4-8 spoken words where the final climax/punchline answer starts in `punchline_quote` so the editor can insert a dramatic 0.5s pause right before it!
5. Do NOT pick overlapping time ranges.
6. Only include clips scoring >= 7.5 out of 10 on standalone clarity, open-loop curiosity + payoff strength.
7. {lang_hint}{focus_line}

Return ONLY valid JSON matching this exact schema:
{{
  "clips": [
    {{
      "start_sec": 124.5,
      "end_sec": 176.0,
      "score": 9.2,
      "self_contained_reason": "1 short sentence explaining the open-loop hook, curiosity build, and closing payoff",
      "hook_overlay": "4 to 6 complete punchy question/hook words (never end on prepositions like at/to/in)",
      "punchline_quote": "exact 4 to 8 words from transcript where final answer/punchline begins",
      "power_words": ["limit", "obstacles", "mindset", "discipline"],
      "callout_pairs": ["NO EXCUSES", "6 MONTHS", "LOCK IN"],
      "title": "Catchy Shorts/Reels title (max 70 chars)",
      "description": "2-3 engaging lines summarizing the value/story for post caption",
      "hashtags": ["#podcast", "#mindset", "#shorts", "#viral"]
    }}
  ]
}}

TRANSCRIPT:
{transcript_block}
"""


def _call_gemini_json(prompt: str, settings: Settings, attempts_per_model: int = 2) -> Optional[dict]:
    candidate_models = list(
        dict.fromkeys(
            [
                settings.gemini_model,
                "gemini-3.8-flash",
                "gemini-3.8-flash-lite",
                "gemini-3.5-flash-lite",
            ]
        )
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.3,
        },
    }
    last_err = ""
    for model_name in candidate_models:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={settings.gemini_api_key}"
        )
        for attempt in range(1, attempts_per_model + 1):
            try:
                resp = requests.post(url, json=payload, timeout=120)
                if resp.ok:
                    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                    return json.loads(raw_text)
                last_err = f"{model_name} HTTP {resp.status_code}: {resp.text[:250]}"
                if resp.status_code == 404:
                    print(f"[analyzer] Gemini model {model_name} not available (404), trying next...")
                    break
                if resp.status_code not in (429, 500, 502, 503, 504):
                    break
                print(f"[analyzer] Gemini {model_name} transient ({resp.status_code}), attempt {attempt}/{attempts_per_model}")
            except (requests.RequestException, KeyError, json.JSONDecodeError) as exc:
                last_err = str(exc)
                print(f"[analyzer] Gemini {model_name} exception (attempt {attempt}/{attempts_per_model}): {exc}")
            if attempt < attempts_per_model:
                time.sleep(attempt * 2)

    print(f"[analyzer] Gemini unavailable across models ({last_err}); falling back to Groq LLM...")
    return None


def _extract_json_obj(text: str) -> dict:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            return json.loads(m.group(0))
        raise


def _discover_groq_chat_models(settings: Settings) -> list[str]:
    preferred = [
        os.getenv("GROQ_LLM_MODEL", "").strip(),
        "openai/gpt-oss-120b",
        "llama-3.3-70b-versatile",
        "qwen/qwen3.8-27b",
        "openai/gpt-oss-20b",
        "llama-3.1-8b-instant",
    ]
    preferred = [m for m in dict.fromkeys(preferred) if m]

    try:
        resp = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            timeout=20,
        )
        if resp.ok:
            blocked_terms = ("whisper", "tts", "orpheus", "guard", "safeguard", "embed")
            available = [
                str(item["id"])
                for item in resp.json().get("data", [])
                if item.get("id") and not any(b in str(item["id"]).lower() for b in blocked_terms)
            ]
            ordered = [m for m in preferred if m in available]
            for m in available:
                if m not in ordered:
                    ordered.append(m)
            if ordered:
                return ordered
    except requests.RequestException as exc:
        print(f"[analyzer] Groq /models discovery warning: {exc}")

    return preferred


def _call_groq_json(prompt: str, settings: Settings) -> dict:
    models = _discover_groq_chat_models(settings)
    headers = {
        "Authorization": f"Bearer {settings.groq_api_key}",
        "Content-Type": "application/json",
    }
    last_err = ""
    for groq_model in models[:5]:
        use_json_mode = True
        for attempt in range(1, 3):
            payload: dict = {
                "model": groq_model,
                "messages": [
                    {"role": "system", "content": "You return only valid JSON matching the requested schema."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.3,
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}

            resp = requests.post(GROQ_CHAT_URL, headers=headers, json=payload, timeout=120)
            if resp.ok:
                content = resp.json()["choices"][0]["message"]["content"]
                return _extract_json_obj(content)

            last_err = f"{groq_model} ({resp.status_code}): {resp.text[:300]}"
            if resp.status_code == 400 and use_json_mode and "response_format" in resp.text:
                use_json_mode = False
                continue
            if resp.status_code == 404:
                print(f"[analyzer] Groq model {groq_model} unavailable (404), trying next...")
                break
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(3)
                continue
            break

    raise RuntimeError(f"Groq LLM fallback failed across available models: {last_err}")


def _compute_target_clips(video_duration: float, configured_max: int) -> int:
    """Scale clip target dynamically with duration unless explicitly pinned via MAX_CLIPS > 0."""
    if configured_max > 0:
        return configured_max
    return max(4, min(20, int(round(video_duration / 480.0)) + 2))


def _build_transcript_windows(
    segments: list,
    window_sec: float = 1200.0,
    overlap_sec: float = 120.0,
    max_chars: int = 18000,
) -> list[str]:
    """Split transcript into overlapping time windows so multi-hour podcasts never get skimmed or cut at boundaries."""
    entries = [
        (seg.start, seg.end, f"[{seg.start:.1f} - {seg.end:.1f}] {seg.text.strip()}")
        for seg in segments
        if seg.text.strip()
    ]
    if not entries:
        return []

    windows: list[str] = []
    idx = 0
    n = len(entries)
    while idx < n:
        win_start = entries[idx][0]
        cur_lines: list[str] = []
        cur_chars = 0
        j = idx
        while j < n:
            s_sec, _e_sec, line = entries[j]
            if cur_lines and ((s_sec - win_start) > window_sec or (cur_chars + len(line) + 1) > max_chars):
                break
            cur_lines.append(line)
            cur_chars += len(line) + 1
            j += 1

        windows.append("\n".join(cur_lines))
        if j >= n:
            break

        # Rewind into an overlap zone so stories crossing window boundaries stay whole
        next_start_sec = max(win_start + 30.0, entries[j][0] - overlap_sec)
        next_idx = idx + 1
        while next_idx < j and entries[next_idx][0] < next_start_sec:
            next_idx += 1
        idx = next_idx if next_idx > idx else j

    return windows


def find_viral_clips(
    transcript: TranscriptResult,
    video_duration: float,
    settings: Settings,
    caption_mode: str,
) -> list[ViralClip]:
    """Analyze transcript in overlapping windows with Gemini Flash (+ Groq fallback) for viral Shorts."""
    target_clips = 1 if settings.test_run else _compute_target_clips(video_duration, settings.max_clips)
    windows = _build_transcript_windows(transcript.segments)
    if not windows:
        return []
    if settings.test_run:
        windows = windows[:1]

    per_window_max = 2 if settings.test_run else max(3, min(5, (target_clips + len(windows) - 1) // len(windows) + 1))
    print(f"[analyzer] Target clips: {target_clips} (test_run={settings.test_run}) across {len(windows)} window(s)...")

    raw_clips: list[dict] = []
    gemini_available = bool(settings.gemini_api_key)
    for idx_w, win_text in enumerate(windows, start=1):
        prompt = _build_clip_prompt(
            win_text,
            video_duration,
            per_window_max,
            settings.min_clip_sec,
            settings.max_clip_sec,
            caption_mode,
            topic_focus=settings.topic_focus,
        )
        parsed = None
        if gemini_available:
            print(f"[analyzer] Analyzing window {idx_w}/{len(windows)} via Gemini...")
            parsed = _call_gemini_json(prompt, settings)
            if parsed is None:
                gemini_available = False
        if parsed is None:
            print(f"[analyzer] Analyzing window {idx_w}/{len(windows)} via Groq LLM fallback...")
            parsed = _call_groq_json(prompt, settings)

        if parsed:
            raw_clips.extend(parsed.get("clips", []))
        if len(windows) > 3 and idx_w < len(windows):
            time.sleep(1.5)

    validated: list[ViralClip] = []
    for item in raw_clips:
        score = float(item.get("score", 8.0))
        if score < 7.0:
            continue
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
        p_words = [str(w).strip().lower() for w in item.get("power_words", []) if str(w).strip()]
        callouts = [str(c).strip().upper() for c in item.get("callout_pairs", []) if str(c).strip()]
        punch_q = str(item.get("punchline_quote", "")).strip()

        validated.append(
            ViralClip(
                index=0,
                start_sec=s_snap,
                end_sec=e_snap,
                score=score,
                hook_overlay=hook,
                title=title,
                description=desc,
                hashtags=tags,
                power_words=p_words,
                callout_pairs=callouts,
                punchline_quote=punch_q,
            )
        )

    ordered_non_overlap = _remove_overlaps(validated)
    if settings.test_run and ordered_non_overlap:
        # Prefer a fast 25-42s preview clip when multiple strong candidates exist in Quick Test mode
        ordered_non_overlap.sort(key=lambda c: (0 if c.duration <= 45.0 else 1, -c.score))
    final_clips = ordered_non_overlap[:target_clips]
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
