"""Transcript loader (.json/.vtt/.srt/.txt), chunked Groq Whisper fallback, and Hinglish transliteration."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import requests

from src.config import Settings

GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


@dataclass
class WordTimestamp:
    word: str
    start: float
    end: float


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str
    words: list[WordTimestamp] = field(default_factory=list)


@dataclass
class TranscriptResult:
    segments: list[TranscriptSegment]
    has_word_timestamps: bool
    source: str


def _parse_ts(ts_str: str) -> float:
    ts_str = ts_str.strip().replace(",", ".")
    parts = ts_str.split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    if len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    return float(parts[0])


def _synthesize_words_for_segment(text: str, start: float, end: float) -> list[WordTimestamp]:
    tokens = [tok for tok in text.strip().split() if tok]
    if not tokens or end <= start:
        return []
    step = (end - start) / len(tokens)
    return [
        WordTimestamp(word=tok, start=start + idx * step, end=start + (idx + 1) * step)
        for idx, tok in enumerate(tokens)
    ]


def _probe_duration(media_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    out = subprocess.check_output(cmd, text=True).strip()
    return float(out)


def _parse_json_transcript(path: Path) -> Optional[TranscriptResult]:
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    segments: list[TranscriptSegment] = []
    has_words = False

    if isinstance(data, dict) and "segments" in data:
        for seg in data["segments"]:
            words = [
                WordTimestamp(
                    word=str(w.get("word", w.get("text", ""))).strip(),
                    start=float(w["start"]),
                    end=float(w["end"]),
                )
                for w in seg.get("words", [])
                if str(w.get("word", w.get("text", ""))).strip()
            ]
            if words:
                has_words = True
            text = str(seg.get("text", "")).strip()
            if text:
                segments.append(
                    TranscriptSegment(
                        start=float(seg["start"]),
                        end=float(seg["end"]),
                        text=text,
                        words=words,
                    )
                )
    elif isinstance(data, dict) and "words" in data:
        words = [
            WordTimestamp(
                word=str(w.get("word", "")).strip(),
                start=float(w["start"]),
                end=float(w["end"]),
            )
            for w in data["words"]
            if str(w.get("word", "")).strip()
        ]
        if words:
            has_words = True
            # Group every ~12 words into a segment for LLM readability
            for i in range(0, len(words), 12):
                chunk = words[i : i + 12]
                segments.append(
                    TranscriptSegment(
                        start=chunk[0].start,
                        end=chunk[-1].end,
                        text=" ".join(w.word for w in chunk),
                        words=chunk,
                    )
                )

    if not segments:
        return None
    return TranscriptResult(segments=segments, has_word_timestamps=has_words, source="uploaded_json")


def _parse_srt(path: Path) -> Optional[TranscriptResult]:
    raw = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    blocks = re.split(r"\r?\n\r?\n+", raw.strip())
    segments: list[TranscriptSegment] = []
    ts_re = re.compile(r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})")

    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        match = None
        ts_idx = -1
        for idx, ln in enumerate(lines[:2]):
            m = ts_re.search(ln)
            if m:
                match = m
                ts_idx = idx
                break
        if not match:
            continue
        start = _parse_ts(match.group(1))
        end = _parse_ts(match.group(2))
        text = re.sub(r"<[^>]+>", "", " ".join(lines[ts_idx + 1 :])).strip()
        if text:
            segments.append(TranscriptSegment(start=start, end=end, text=text))

    if not segments:
        return None
    return TranscriptResult(segments=segments, has_word_timestamps=False, source="uploaded_srt")


def _parse_vtt(path: Path) -> Optional[TranscriptResult]:
    raw = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    blocks = re.split(r"\r?\n\r?\n+", raw.strip())
    ts_re = re.compile(
        r"((?:\d{1,2}:)?\d{2}:\d{2}\.\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}\.\d{1,3})"
    )
    inline_word_re = re.compile(r"<((?:\d{1,2}:)?\d{2}:\d{2}\.\d{1,3})><c>(.*?)</c>")

    segments: list[TranscriptSegment] = []
    has_words = False
    seen_texts: set[str] = set()

    for block in blocks:
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines or lines[0].startswith("WEBVTT") or lines[0].startswith("NOTE"):
            continue
        match = None
        ts_idx = -1
        for idx, ln in enumerate(lines[:2]):
            m = ts_re.search(ln)
            if m:
                match = m
                ts_idx = idx
                break
        if not match:
            continue
        start = _parse_ts(match.group(1))
        end = _parse_ts(match.group(2))
        body = " ".join(lines[ts_idx + 1 :])

        words: list[WordTimestamp] = []
        if "<c>" in body:
            # Parse YouTube inline word timestamps
            first_tag_pos = body.find("<")
            lead_text = re.sub(r"<[^>]+>", "", body[:first_tag_pos]).strip()
            inline_matches = list(inline_word_re.finditer(body))
            if lead_text and inline_matches:
                first_ts = _parse_ts(inline_matches[0].group(1))
                for tok in lead_text.split():
                    words.append(WordTimestamp(word=tok, start=start, end=first_ts))
            for i, wm in enumerate(inline_matches):
                w_start = _parse_ts(wm.group(1))
                w_end = _parse_ts(inline_matches[i + 1].group(1)) if i + 1 < len(inline_matches) else end
                w_txt = wm.group(2).strip()
                for tok in w_txt.split():
                    words.append(WordTimestamp(word=tok, start=w_start, end=max(w_end, w_start + 0.05)))
            if words:
                has_words = True

        clean_text = re.sub(r"<[^>]+>", "", body).strip()
        if not clean_text:
            continue
        # Deduplicate rolling YouTube auto-captions
        norm_key = f"{round(start, 1)}:{clean_text}"
        if norm_key in seen_texts:
            continue
        seen_texts.add(norm_key)
        segments.append(TranscriptSegment(start=start, end=end, text=clean_text, words=words))

    if not segments:
        return None
    return TranscriptResult(segments=segments, has_word_timestamps=has_words, source="uploaded_vtt")


def _parse_timestamped_txt(path: Path) -> Optional[TranscriptResult]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    line_re = re.compile(r"^\[?((?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?)\]?\s*[-:]?\s*(.+)$")
    parsed: list[tuple[float, str]] = []
    for ln in lines:
        m = line_re.match(ln.strip())
        if m:
            parsed.append((_parse_ts(m.group(1)), m.group(2).strip()))

    if len(parsed) < 3:
        # Plain .txt without timestamps cannot be sliced reliably without Whisper
        return None

    segments: list[TranscriptSegment] = []
    for i, (start, txt) in enumerate(parsed):
        end = parsed[i + 1][0] if i + 1 < len(parsed) else start + 5.0
        if txt:
            segments.append(TranscriptSegment(start=start, end=max(end, start + 0.5), text=txt))

    return TranscriptResult(segments=segments, has_word_timestamps=False, source="uploaded_txt")


def load_uploaded_transcript(path: Path) -> Optional[TranscriptResult]:
    ext = path.suffix.lower()
    if ext == ".json":
        return _parse_json_transcript(path)
    if ext == ".vtt":
        return _parse_vtt(path)
    if ext == ".srt":
        return _parse_srt(path)
    if ext == ".txt":
        return _parse_timestamped_txt(path)
    return None


def _call_groq_whisper(audio_path: Path, settings: Settings) -> dict:
    headers = {"Authorization": f"Bearer {settings.groq_api_key}"}
    with open(audio_path, "rb") as fh:
        files = {"file": (audio_path.name, fh, "audio/mpeg")}
        data = [
            ("model", settings.groq_whisper_model),
            ("response_format", "verbose_json"),
            ("timestamp_granularities[]", "word"),
            ("timestamp_granularities[]", "segment"),
        ]
        resp = requests.post(GROQ_TRANSCRIPTION_URL, headers=headers, files=files, data=data, timeout=180)
    if not resp.ok:
        raise RuntimeError(f"Groq Whisper failed ({resp.status_code}): {resp.text[:400]}")
    return resp.json()


def transcribe_video_groq(video_path: Path, work_dir: Path, settings: Settings) -> TranscriptResult:
    """Extract lightweight mono audio chunks (<5 MB each) and transcribe via Groq Whisper."""
    chunk_dir = work_dir / "audio_chunks"
    chunk_dir.mkdir(parents=True, exist_ok=True)
    chunk_pattern = str(chunk_dir / "chunk_%03d.mp3")

    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "32k",
        "-f",
        "segment",
        "-segment_time",
        "900",
        "-reset_timestamps",
        "1",
        chunk_pattern,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    chunks = sorted(chunk_dir.glob("chunk_*.mp3"))
    if not chunks:
        raise RuntimeError("No audio chunks extracted from video.")

    all_segments: list[TranscriptSegment] = []
    has_words = False
    offset = 0.0

    for chunk in chunks:
        print(f"[transcriber] Transcribing {chunk.name} (offset={offset:.1f}s)...")
        data = _call_groq_whisper(chunk, settings)
        chunk_words = [
            WordTimestamp(
                word=str(w["word"]).strip(),
                start=float(w["start"]) + offset,
                end=float(w["end"]) + offset,
            )
            for w in data.get("words", [])
            if str(w.get("word", "")).strip()
        ]
        if chunk_words:
            has_words = True

        raw_segs = data.get("segments", [])
        if raw_segs:
            sorted_words = sorted(chunk_words, key=lambda w: (w.start, w.end))
            w_cursor = 0
            n_words = len(sorted_words)
            for s_idx, seg in enumerate(raw_segs):
                s_start = float(seg["start"]) + offset
                s_end = float(seg["end"]) + offset
                next_start = float(raw_segs[s_idx + 1]["start"]) + offset if (s_idx + 1) < len(raw_segs) else float("inf")
                cutoff_end = (s_end + next_start) * 0.5 if next_start < s_end + 0.35 else (s_end + 0.15)
                txt = str(seg.get("text", "")).strip()
                if not txt or s_end <= s_start:
                    continue
                seg_words: list[WordTimestamp] = []
                while w_cursor < n_words and sorted_words[w_cursor].start < cutoff_end:
                    w = sorted_words[w_cursor]
                    if w.start >= s_start - 0.15:
                        seg_words.append(
                            WordTimestamp(
                                word=w.word,
                                start=max(s_start, w.start),
                                end=min(s_end + 0.2, max(w.start + 0.05, w.end)),
                            )
                        )
                    w_cursor += 1
                if not seg_words and chunk_words:
                    seg_words = _synthesize_words_for_segment(txt, s_start, s_end)
                all_segments.append(
                    TranscriptSegment(start=s_start, end=s_end, text=txt, words=seg_words)
                )
        elif chunk_words:
            for i in range(0, len(chunk_words), 10):
                grp = chunk_words[i : i + 10]
                all_segments.append(
                    TranscriptSegment(
                        start=grp[0].start,
                        end=grp[-1].end,
                        text=" ".join(w.word for w in grp),
                        words=grp,
                    )
                )

        offset += _probe_duration(chunk)

    return TranscriptResult(segments=all_segments, has_word_timestamps=has_words, source="groq_whisper")


def get_clip_caption_words(
    clip_video_path: Path,
    clip_start_sec: float,
    clip_end_sec: float,
    full_transcript: TranscriptResult,
    settings: Settings,
) -> tuple[list[WordTimestamp], list[TranscriptSegment]]:
    """
    Smart hybrid caption timing for a single cut clip:
    1. If full_transcript already has word timestamps -> slice directly (0 API calls).
    2. Otherwise run Groq Whisper on the tiny cut clip for Hormozi word-level timing.
    3. If Groq Whisper hits any error/rate-limit -> fall back cleanly to sliced segments!
    """
    sliced_segs: list[TranscriptSegment] = []
    sliced_words: list[WordTimestamp] = []

    for seg in full_transcript.segments:
        if seg.end < clip_start_sec or seg.start > clip_end_sec:
            continue
        rel_start = max(0.0, seg.start - clip_start_sec)
        rel_end = min(clip_end_sec - clip_start_sec, seg.end - clip_start_sec)
        if rel_end <= rel_start:
            continue
        seg_words = [
            WordTimestamp(
                word=w.word,
                start=max(0.0, w.start - clip_start_sec),
                end=min(clip_end_sec - clip_start_sec, w.end - clip_start_sec),
            )
            for w in seg.words
            if w.end >= clip_start_sec and w.start <= clip_end_sec
        ]
        if full_transcript.has_word_timestamps and not seg_words and seg.text.strip():
            seg_words = _synthesize_words_for_segment(seg.text, rel_start, rel_end)
        sliced_segs.append(TranscriptSegment(start=rel_start, end=rel_end, text=seg.text, words=seg_words))
        sliced_words.extend(seg_words)

    if full_transcript.has_word_timestamps and sliced_words:
        deduped: list[WordTimestamp] = []
        for w in sorted(sliced_words, key=lambda x: (x.start, x.end)):
            if deduped and w.word.strip().lower() == deduped[-1].word.strip().lower() and abs(w.start - deduped[-1].start) <= 0.10:
                deduped[-1] = WordTimestamp(word=deduped[-1].word, start=deduped[-1].start, end=max(deduped[-1].end, w.end))
                continue
            deduped.append(w)
        return deduped, sliced_segs

    # Try clip-level Groq Whisper for crisp word-by-word captions
    clip_audio = clip_video_path.with_suffix(".mp3")
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(clip_video_path),
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-b:a",
                "48k",
                str(clip_audio),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        data = _call_groq_whisper(clip_audio, settings)
        words = [
            WordTimestamp(word=str(w["word"]).strip(), start=float(w["start"]), end=float(w["end"]))
            for w in data.get("words", [])
            if str(w.get("word", "")).strip()
        ]
        segs = [
            TranscriptSegment(start=float(s["start"]), end=float(s["end"]), text=str(s["text"]).strip())
            for s in data.get("segments", [])
            if str(s.get("text", "")).strip()
        ]
        if words:
            return words, segs or sliced_segs
    except Exception as exc:
        print(f"[transcriber] Clip Groq Whisper fallback triggered: {exc}")
    finally:
        if clip_audio.exists():
            clip_audio.unlink()

    return [], sliced_segs


_PURE_HESITATION_FILLERS = {
    "uh", "um", "umm", "uhh", "uhhh", "ah", "ahh", "ahhh",
    "er", "erm", "hmm", "hm", "mm", "mhm", "huh",
}


def _norm_tok(w: str) -> str:
    return re.sub(r"[^a-zA-Z0-9']", "", w).lower()


def _is_removable_filler(words: list[WordTimestamp], idx: int) -> bool:
    raw = words[idx].word.strip()
    tok = _norm_tok(raw)
    if not tok:
        return False
    if tok in _PURE_HESITATION_FILLERS:
        return True
    prev_gap = (words[idx].start - words[idx - 1].end) if idx > 0 else 1.0
    next_gap = (words[idx + 1].start - words[idx].end) if (idx + 1 < len(words)) else 1.0
    # Stutter duplicate ("ko ko ko", "itap itap") within 0.55s
    if idx > 0 and tok == _norm_tok(words[idx - 1].word) and prev_gap <= 0.55:
        return True
    # Isolated verbal-tic "yeah" or hesitant ", like," surrounded by pauses
    if tok == "yeah" and (prev_gap >= 0.14 or next_gap >= 0.14 or raw.endswith((",", "."))):
        return True
    if tok == "like" and ((prev_gap >= 0.16 and next_gap >= 0.16) or raw.endswith(",")):
        return True
    return False


def build_smart_retimed_timeline(
    words: list[WordTimestamp],
    segments: list[TranscriptSegment],
    clip_duration: float,
    punchline_quote: str = "",
    trim_silences: bool = True,
    remove_fillers: bool = True,
    punchline_pause: bool = True,
) -> tuple[list[WordTimestamp], list[TranscriptSegment], list[dict]]:
    """
    Build frame-accurate timeline ops to:
    1) Remove hesitation fillers (uh, ah, like, yeah, stutters) from both captions and audio.
    2) Cut silent gaps > 0.25s down to a crisp ~0.09s breath.
    3) Insert a 0.45s dramatic beat pause right before the closing punchline.
    Returns (retimed_words, retimed_segments, timeline_ops).
    """
    if not words or clip_duration <= 1.0:
        return words, segments, []

    sorted_w = sorted(words, key=lambda x: (x.start, x.end))
    kept_words: list[WordTimestamp] = []
    cut_intervals: list[tuple[float, float]] = []

    for i, w in enumerate(sorted_w):
        if remove_fillers and _is_removable_filler(sorted_w, i):
            cs = max(0.0, w.start + 0.015)
            ce = min(clip_duration, w.end - 0.015)
            if ce - cs >= 0.06:
                cut_intervals.append((cs, ce))
            continue
        kept_words.append(w)

    if not kept_words:
        return words, segments, []

    if trim_silences:
        # Trim dead lead-in before first spoken word
        if kept_words[0].start > 0.14:
            cut_intervals.append((0.0, kept_words[0].start - 0.06))
        # Cut silent gaps > 0.25s between kept words down to 0.09s
        for i in range(len(kept_words) - 1):
            gap = kept_words[i + 1].start - kept_words[i].end
            if gap > 0.25:
                c0 = kept_words[i].end + 0.045
                c1 = kept_words[i + 1].start - 0.045
                if c1 - c0 >= 0.08:
                    cut_intervals.append((c0, c1))
        # Tight loopable ending: trim long dead tail after final word
        if clip_duration - kept_words[-1].end > 0.28:
            cut_intervals.append((kept_words[-1].end + 0.14, clip_duration))

    # Locate punchline start in the closing half of kept_words
    punch_src_t: Optional[float] = None
    if punchline_pause and punchline_quote.strip():
        q_toks = [_norm_tok(t) for t in punchline_quote.split() if len(_norm_tok(t)) >= 2]
        if q_toks:
            min_idx = max(1, int(len(kept_words) * 0.48))
            best_score, best_idx = 0, -1
            win = max(2, len(q_toks))
            for idx_k in range(min_idx, len(kept_words)):
                slice_toks = {_norm_tok(x.word) for x in kept_words[idx_k : min(len(kept_words), idx_k + win + 2)]}
                sc = sum(1 for qt in q_toks if qt in slice_toks)
                if sc > best_score and _norm_tok(kept_words[idx_k].word) in q_toks:
                    best_score = sc
                    best_idx = idx_k
            if best_idx >= 0 and best_score >= min(2, len(q_toks)):
                punch_src_t = max(0.05, kept_words[best_idx].start - 0.02)

    # Merge cut intervals and keep at most 26 cuts (drop smallest cuts first for fast FFmpeg concat)
    cut_intervals.sort()
    merged_cuts: list[tuple[float, float]] = []
    for cs, ce in cut_intervals:
        if ce <= cs:
            continue
        if merged_cuts and cs <= merged_cuts[-1][1] + 0.03:
            merged_cuts[-1] = (merged_cuts[-1][0], max(merged_cuts[-1][1], ce))
        else:
            merged_cuts.append((cs, ce))
    if len(merged_cuts) > 26:
        merged_cuts.sort(key=lambda x: x[1] - x[0], reverse=True)
        merged_cuts = sorted(merged_cuts[:26])

    # Build keep intervals as complement of merged_cuts inside [0, clip_duration]
    keep_pieces: list[tuple[float, float]] = []
    cursor = 0.0
    for cs, ce in merged_cuts:
        if cs > cursor + 0.05:
            keep_pieces.append((cursor, cs))
        cursor = max(cursor, ce)
    if clip_duration > cursor + 0.05:
        keep_pieces.append((cursor, clip_duration))

    if not keep_pieces:
        return kept_words, segments, []

    ops: list[dict] = []
    pause_dur = 0.45
    pause_inserted = False
    for ka, kb in keep_pieces:
        if punch_src_t is not None and not pause_inserted and ka + 0.08 < punch_src_t < kb - 0.08:
            ops.append({"type": "keep", "src_start": ka, "src_end": punch_src_t})
            ops.append({"type": "pause", "at_src": punch_src_t, "duration": pause_dur})
            ops.append({"type": "keep", "src_start": punch_src_t, "src_end": kb})
            pause_inserted = True
        else:
            if punch_src_t is not None and not pause_inserted and abs(ka - punch_src_t) <= 0.12 and ops:
                ops.append({"type": "pause", "at_src": ka, "duration": pause_dur})
                pause_inserted = True
            ops.append({"type": "keep", "src_start": ka, "src_end": kb})

    if not merged_cuts and not pause_inserted:
        return kept_words, segments, []

    # Assign cumulative destination start times
    dst_cursor = 0.0
    for op in ops:
        op["dst_start"] = dst_cursor
        if op["type"] == "keep":
            dst_cursor += op["src_end"] - op["src_start"]
        else:
            dst_cursor += op["duration"]
        op["dst_end"] = dst_cursor

    def _remap(src_t: float, prefer_after_pause: bool = True) -> float:
        keep_ops = [o for o in ops if o["type"] == "keep"]
        for k_i, o in enumerate(keep_ops):
            if src_t < o["src_start"]:
                return o["dst_start"]
            if o["src_start"] <= src_t <= o["src_end"]:
                # Check if src_t sits on boundary split by a pause
                if (not prefer_after_pause) and abs(src_t - o["src_end"]) < 1e-4:
                    return o["dst_end"]
                return o["dst_start"] + (src_t - o["src_start"])
        return keep_ops[-1]["dst_end"] if keep_ops else src_t

    retimed_words: list[WordTimestamp] = []
    for w in kept_words:
        ns = _remap(w.start, prefer_after_pause=True)
        ne = _remap(w.end, prefer_after_pause=False)
        if ne <= ns + 0.02:
            ne = ns + max(0.08, min(0.45, w.end - w.start))
        retimed_words.append(WordTimestamp(word=w.word, start=ns, end=ne))

    retimed_segs: list[TranscriptSegment] = []
    for seg in segments:
        ns = _remap(seg.start, prefer_after_pause=True)
        ne = _remap(seg.end, prefer_after_pause=False)
        if ne > ns + 0.05:
            retimed_segs.append(TranscriptSegment(start=ns, end=ne, text=seg.text, words=retimed_words))

    return retimed_words, retimed_segs, ops


def _has_hindi_or_urdu(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if (
            0x0900 <= code <= 0x097F  # Devanagari (Hindi)
            or 0x0600 <= code <= 0x06FF  # Arabic / Urdu
            or 0x0750 <= code <= 0x077F  # Arabic Supplement
            or 0xFB50 <= code <= 0xFDFF  # Arabic Presentation Forms-A
            or 0xFE70 <= code <= 0xFEFF  # Arabic Presentation Forms-B
        ):
            return True
    return False


def maybe_transliterate_to_hinglish(
    words: list[WordTimestamp],
    segments: list[TranscriptSegment],
    settings: Settings,
) -> tuple[list[WordTimestamp], list[TranscriptSegment]]:
    """Convert Devanagari (Hindi) & Arabic/Urdu scripts to Roman Hinglish while keeping English untouched."""
    has_non_latin = any(
        _has_hindi_or_urdu(item)
        for item in ([w.word for w in words] + [s.text for s in segments])
    )
    if not has_non_latin:
        return words, segments

    if words:
        tokens = [w.word for w in words]
        mapped = _gemini_transliterate_list(tokens, settings)
        if mapped and len(mapped) == len(words):
            words = [WordTimestamp(word=m, start=w.start, end=w.end) for w, m in zip(words, mapped)]

    if segments:
        texts = [s.text for s in segments]
        mapped_segs = _gemini_transliterate_list(texts, settings)
        if mapped_segs and len(mapped_segs) == len(segments):
            segments = [
                TranscriptSegment(start=s.start, end=s.end, text=m, words=s.words)
                for s, m in zip(segments, mapped_segs)
            ]

    return words, segments


def _gemini_transliterate_list(items: list[str], settings: Settings) -> Optional[list[str]]:
    if not items:
        return items

    result = list(items)
    batch_size = 25
    for start_idx in range(0, len(items), batch_size):
        batch = items[start_idx : start_idx + batch_size]
        indexed_in = [{"i": idx, "w": tok} for idx, tok in enumerate(batch)]
        prompt = (
            "Transliterate any Hindi (Devanagari) or Urdu (Arabic script) words into clean natural Roman Hinglish "
            "(e.g., 'अच्छा फ्रोडी' -> 'achha fraudy', 'یہ کیا بات ہے' -> 'ye kya baat hai', 'तेल बेच' -> 'tel bech'). "
            "Keep all English words completely unchanged in English. "
            'Return ONLY valid JSON: {"items": [{"i": 0, "t": "..."}, ...]} matching every input index i.\n\n'
            + json.dumps(indexed_in, ensure_ascii=False)
        )
        mapped = _transliterate_batch_llm(prompt, len(batch), settings)
        for idx, tok in mapped.items():
            if 0 <= idx < len(batch) and tok:
                result[start_idx + idx] = tok

    # Targeted cleanup pass if LLM missed any single word (e.g., leftover Devanagari/Urdu)
    leftover_indices = [i for i, tok in enumerate(result) if _has_hindi_or_urdu(tok)]
    if leftover_indices:
        leftover_payload = [{"i": idx, "w": result[idx]} for idx in leftover_indices[:30]]
        retry_prompt = (
            "Convert every single word below from Devanagari/Urdu into clean Roman Hinglish letters "
            "(no Devanagari or Arabic characters allowed in output). "
            'Return ONLY valid JSON: {"items": [{"i": 0, "t": "..."}]}.\n\n'
            + json.dumps(leftover_payload, ensure_ascii=False)
        )
        retried = _transliterate_batch_llm(retry_prompt, len(leftover_payload), settings)
        for idx, tok in retried.items():
            if 0 <= idx < len(result) and tok and not _has_hindi_or_urdu(tok):
                result[idx] = tok

    return result


def _transliterate_batch_llm(prompt: str, expected_len: int, settings: Settings) -> dict[int, str]:
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    for model_name in list(dict.fromkeys([settings.gemini_model, "gemini-3.8-flash", "gemini-3.8-flash-lite"])):
        model_url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={settings.gemini_api_key}"
        )
        try:
            resp = requests.post(model_url, json=payload, timeout=60)
            if resp.ok:
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
                parsed = json.loads(text)
                rows = parsed.get("items", []) if isinstance(parsed, dict) else []
                if rows:
                    return {int(r["i"]): str(r["t"]).strip() for r in rows if "i" in r and "t" in r}
        except Exception as exc:
            print(f"[transcriber] Gemini {model_name} transliteration warning: {exc}")

    # Fallback to dynamically discovered Groq LLM for Hinglish transliteration
    try:
        m_resp = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {settings.groq_api_key}"},
            timeout=20,
        )
        blocked = ("whisper", "tts", "orpheus", "guard", "safeguard", "embed")
        avail = (
            [str(x["id"]) for x in m_resp.json().get("data", []) if x.get("id") and not any(b in str(x["id"]).lower() for b in blocked)]
            if m_resp.ok
            else []
        )
        groq_model = next(
            (m for m in ("openai/gpt-oss-120b", "llama-3.3-70b-versatile", "qwen/qwen3.8-27b", "openai/gpt-oss-20b", "llama-3.1-8b-instant") if m in avail),
            avail[0] if avail else "openai/gpt-oss-120b",
        )
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={"Authorization": f"Bearer {settings.groq_api_key}", "Content-Type": "application/json"},
            json={
                "model": groq_model,
                "messages": [
                    {"role": "system", "content": 'Return ONLY valid JSON: {"items": [{"i": 0, "t": "..."}]}.'},
                    {"role": "user", "content": prompt},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
            },
            timeout=60,
        )
        if resp.ok:
            data = json.loads(resp.json()["choices"][0]["message"]["content"])
            rows = data.get("items", []) if isinstance(data, dict) else []
            if rows:
                return {int(r["i"]): str(r["t"]).strip() for r in rows if "i" in r and "t" in r}
    except Exception as exc:
        print(f"[transcriber] Groq transliteration fallback warning: {exc}")
    return {}
