"""Main pipeline orchestrator invoked by GitHub Actions."""

from __future__ import annotations

import os
import subprocess
import traceback
from pathlib import Path

from src.analyzer import find_viral_clips, write_metadata_file
from src.config import Settings, parse_caption_mode, resolve_aspect_and_style
from src.editor import render_short_clip
from src.gdrive import GDriveClient
from src.notifier import TelegramNotifier
from src.transcriber import load_uploaded_transcript, transcribe_video_groq


def _probe_video_duration(video_path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(video_path),
        ],
        text=True,
    ).strip()
    return float(out)


def run_pipeline() -> None:
    settings = Settings.from_env()

    file_id = os.environ["INPUT_FILE_ID"].strip()
    file_name = os.getenv("INPUT_FILE_NAME", "").strip()
    transcript_id = os.getenv("INPUT_TRANSCRIPT_ID", "").strip()
    aspect_ratio = os.getenv("INPUT_ASPECT_RATIO", "9x16").strip()
    face_tracking = os.getenv("INPUT_FACE_TRACKING", "single").strip()
    visual_style = os.getenv("INPUT_VISUAL_STYLE", "").strip()
    caption_mode = os.getenv("INPUT_CAPTION_MODE", "english").strip()
    chat_id = os.getenv("INPUT_CHAT_ID", settings.allowed_telegram_user_id).strip()

    aspect_ratio, visual_style = resolve_aspect_and_style(aspect_ratio, visual_style)

    notifier = TelegramNotifier(settings.telegram_bot_token, chat_id)
    drive = GDriveClient(settings)

    try:
        if settings.font_gdrive_id and settings.font_choice not in ("auto", ""):
            font_dest = settings.assets_dir / "fonts" / Path(settings.font_choice).name
            if not font_dest.exists():
                print(f"[main] Downloading custom phone font {font_dest.name} from Drive ({settings.font_gdrive_id})...")
                drive.download_file(settings.font_gdrive_id, font_dest)

        if not file_name:
            meta = drive.get_file_metadata(file_id)
            file_name = meta["name"]

        mode_tag = "⚡ <b>QUICK TEST RUN</b> (1 Short only, Drive untouched)" if settings.test_run else "⚙️ <b>Pipeline Started</b>"
        notifier.send_message(
            f"{mode_tag}\n"
            f"🎬 Video: <code>{file_name}</code>\n"
            f"📐 <code>{aspect_ratio}</code> | 👤 <code>{face_tracking}</code> | 🎨 <code>{visual_style}</code> | 💬 <code>{caption_mode}</code>",
            chat_id=chat_id,
        )

        # 1. Download source video
        video_path = settings.work_dir / file_name
        print(f"[main] Downloading video {file_name} ({file_id})...")
        drive.download_file(file_id, video_path)
        video_duration = _probe_video_duration(video_path)

        # 2. Load matching transcript if present, otherwise transcribe via Groq Whisper
        transcript = None
        matched_transcript_meta = None
        if transcript_id:
            matched_transcript_meta = drive.get_file_metadata(transcript_id)
        else:
            matched_transcript_meta = drive.find_matching_transcript(settings.raw_folder_id, file_name)

        if matched_transcript_meta:
            t_path = settings.work_dir / matched_transcript_meta["name"]
            print(f"[main] Downloading matching transcript: {t_path.name}")
            drive.download_file(matched_transcript_meta["id"], t_path)
            transcript = load_uploaded_transcript(t_path)

        if transcript is None:
            print("[main] No usable timestamped transcript found; running Groq Whisper...")
            transcript = transcribe_video_groq(video_path, settings.work_dir, settings)
        else:
            print(f"[main] Loaded transcript from {transcript.source} ({len(transcript.segments)} segments)")

        # 3. Find viral self-contained clips with Gemini
        notifier.send_message("🧠 Analyzing transcript for best viral hooks & self-contained clips...", chat_id=chat_id)
        caption_lang, _ = parse_caption_mode(caption_mode)
        clips = find_viral_clips(transcript, video_duration, settings, caption_lang)
        if not clips:
            raise RuntimeError("Gemini could not find any self-contained viral clips meeting quality criteria.")

        out_dir = settings.work_dir / "output"
        out_dir.mkdir(parents=True, exist_ok=True)

        # Download selected Background Music track(s) from Google Drive if enabled
        bgm_tracks: list[Path] = []
        if settings.bgm_mode != "off" and settings.bgm_volume > 0:
            bgm_dir = settings.assets_dir / "music"
            bgm_dir.mkdir(parents=True, exist_ok=True)
            if settings.bgm_ids:
                for idx_b, b_id in enumerate(settings.bgm_ids):
                    try:
                        b_meta = drive.get_file_metadata(b_id)
                        b_name = Path(b_meta.get("name") or f"bgm_{idx_b}.mp3").name
                        b_dest = bgm_dir / f"{b_id}_{b_name}"
                        if not b_dest.exists():
                            print(f"[main] Downloading BGM track {b_name} ({b_id})...")
                            drive.download_file(b_id, b_dest)
                        bgm_tracks.append(b_dest)
                    except Exception as exc:
                        print(f"[main] Warning: could not download BGM {b_id}: {exc}")
            else:
                try:
                    for item in drive.list_audio_files(settings.raw_folder_id)[:10]:
                        b_dest = bgm_dir / f"{item['id']}_{Path(item['name']).name}"
                        if not b_dest.exists():
                            print(f"[main] Downloading Drive BGM {item['name']}...")
                            drive.download_file(item["id"], b_dest)
                        bgm_tracks.append(b_dest)
                except Exception as exc:
                    print(f"[main] Warning: could not list Drive BGM tracks: {exc}")

        # 4. Render each Short
        notifier.send_message(f"🎬 Found <b>{len(clips)}</b> strong clips. Rendering now...", chat_id=chat_id)
        rendered_files: list[Path] = []
        for clip in clips:
            clip_bgm: Path | None = None
            if settings.bgm_mode == "same" and bgm_tracks:
                clip_bgm = bgm_tracks[0]
            elif settings.bgm_mode == "rotate" and bgm_tracks:
                clip_bgm = bgm_tracks[(clip.index - 1) % len(bgm_tracks)]
            print(f"[main] Rendering Short {clip.index}/{len(clips)}: {clip.filename}")
            rendered = render_short_clip(
                source_video=video_path,
                clip=clip,
                transcript=transcript,
                aspect_ratio=aspect_ratio,
                face_tracking=face_tracking,
                caption_mode=caption_mode,
                out_dir=out_dir,
                settings=settings,
                visual_style=visual_style,
                bg_music_track=clip_bgm,
            )
            rendered_files.append(rendered)

        # 5. Write metadata.txt
        meta_txt_path = out_dir / "metadata.txt"
        write_metadata_file(clips, file_name, meta_txt_path)

        # 6 & 7. Upload to Ready_Shorts & move to Processed_Videos ONLY on Full Run
        ready_subfolder = {}
        if not settings.test_run:
            video_stem = Path(file_name).stem
            ready_subfolder = drive.get_or_create_folder(settings.ready_folder_id, video_stem)
            drive.upload_file(meta_txt_path, ready_subfolder["id"], mime_type="text/plain")
            for mp4 in rendered_files:
                drive.upload_file(mp4, ready_subfolder["id"], mime_type="video/mp4")

            drive.move_file(file_id, settings.raw_folder_id, settings.processed_folder_id)
            if matched_transcript_meta:
                drive.move_file(
                    matched_transcript_meta["id"],
                    settings.raw_folder_id,
                    settings.processed_folder_id,
                )

        # 8. Deliver to Telegram (non-fatal if a file exceeds 49 MB or hits network limits)
        if not settings.test_run:
            notifier.send_document(meta_txt_path, caption=f"📝 Metadata for {file_name}", chat_id=chat_id)
        for clip, mp4 in zip(clips, rendered_files):
            badge = "⚡ <b>TEST PREVIEW</b>" if settings.test_run else f"🔥 <b>Short {clip.index}/{len(clips)}</b>"
            caption = (
                f"{badge} (Score {clip.score:.1f}/10)\n"
                f"<b>{clip.title}</b>\n"
                f"{' '.join(clip.hashtags[:8])}"
            )
            sent = notifier.send_video(mp4, caption=caption, chat_id=chat_id)
            if not sent:
                notifier.send_message(
                    f"⚠️ Could not attach <code>{mp4.name}</code> directly (size/network)."
                    + ("" if settings.test_run else " Saved safely in Google Drive."),
                    chat_id=chat_id,
                )

        if settings.test_run:
            done_msg = (
                "✅ <b>Quick Test Finished!</b>\n"
                "🧪 <b>Source video stayed in <code>/Raw_Videos</code></b> and was NOT saved to <code>/Processed_Videos</code> or <code>/Ready_Shorts</code>.\n"
                "Send /start to test another style or run Full Mode!"
            )
        else:
            folder_link = ready_subfolder.get("webViewLink", "")
            done_msg = (
                f"✅ <b>All Done!</b>\n"
                f"Generated <b>{len(rendered_files)}</b> Shorts + <code>metadata.txt</code>.\n"
                f"📦 Source moved to <code>/Processed_Videos</code>."
            )
            if folder_link:
                done_msg += f"\n📁 <a href=\"{folder_link}\">Open Output Folder in Drive</a>"
        notifier.send_message(done_msg, chat_id=chat_id)

    except Exception as exc:
        tb = traceback.format_exc()
        print(tb)
        notifier.send_error_with_retry(
            error_text=f"{exc}\n\n{tb[-900:]}",
            file_id=file_id,
            aspect_ratio=aspect_ratio,
            face_tracking=face_tracking,
            caption_mode=caption_mode,
            chat_id=chat_id,
            visual_style=visual_style,
            kinetic_extras=settings.kinetic_extras,
            test_run=settings.test_run,
        )
        raise


if __name__ == "__main__":
    run_pipeline()
