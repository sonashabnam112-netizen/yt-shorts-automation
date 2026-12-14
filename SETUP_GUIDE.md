# Viral Shorts Cloud Automation — Setup Guide (\$0/Month)

This project runs **24/7 for free** using:
- **Cloudflare Workers + KV**: Always-on Telegram bot (`/start` GDrive browser, Aspect Ratio -> Face Tracking -> Captions prompts)
- **GitHub Actions**: On-demand cloud video processing (`FFmpeg`, `MediaPipe` active-speaker tracking, `metadata.txt`, GDrive move/upload)
- **Groq Whisper + Gemini Flash (Free Tiers)**: Fast transcription fallback, Hinglish transliteration, and self-contained viral hook detection

---

## Step 1: Create 3 Google Drive Folders

In your Google Drive (`My Drive`), create 3 folders:
1. `Raw_Videos` (drop your videos and optional matching `.srt` / `.vtt` / `.json` / `.txt` transcripts here)
2. `Processed_Videos` (completed raw videos + transcripts are moved here automatically)
3. `Ready_Shorts` (finished Shorts + `metadata.txt` are uploaded into subfolders here)

Open each folder in your browser and copy the ID from the URL (`https://drive.google.com/drive/folders/<FOLDER_ID>`):
- `RAW_FOLDER_ID`
- `PROCESSED_FOLDER_ID`
- `READY_FOLDER_ID`

---

## Step 2: Create Google OAuth Refresh Token (Important for Personal Gmail)

*(Personal Gmail accounts do not allow Service Accounts to upload new files; using an OAuth Refresh Token avoids `403 storage quota` errors.)*

1. Go to [Google Cloud Console](https://console.cloud.google.com/) and create a new project.
2. Search and enable **Google Drive API**.
3. Go to **Google Auth Platform / OAuth consent screen**:
   - Choose **External**.
   - Add your Gmail address.
   - Under **Audience / Publishing status**, click **Publish App** (set to **In Production**) — you do *not* need to submit for Google verification for personal use. Clicking **Publish App** prevents your refresh token from expiring every 7 days.
4. Go to **Clients** -> **Create Client** -> **Desktop app**, and copy:
   - `GDRIVE_CLIENT_ID`
   - `GDRIVE_CLIENT_SECRET`
5. Run the helper script once on your Mac:
   ```bash
   python3 -m pip install google-auth-oauthlib
   python3 scripts/get_gdrive_token.py
   ```
   Sign in with your Gmail (if Google shows "App isn't verified", click **Advanced -> Go to <app> (unsafe)**) and copy `GDRIVE_REFRESH_TOKEN`.

---

## Step 3: Collect Free API Keys

1. **Telegram Bot**:
   - Message `@BotFather` -> `/newbot` -> copy `TELEGRAM_BOT_TOKEN`.
   - Message `@userinfobot` -> copy your numeric ID as `ALLOWED_TELEGRAM_USER_ID`.
2. **Gemini API**:
   - Go to [Google AI Studio](https://aistudio.google.com/) -> Create API Key -> `GEMINI_API_KEY`.
3. **Groq API**:
   - Go to [Groq Console](https://console.groq.com/) -> API Keys -> `GROQ_API_KEY`.

---

## Step 4: Push to a Private GitHub Repo & Add Secrets

1. Create a **Private** repository on GitHub (e.g., `yt-shorts-automation`) and push this folder to `main`.
2. Create a **Fine-grained Personal Access Token** (GitHub Settings -> Developer Settings -> Personal access tokens -> Fine-grained tokens):
   - Repository access: **Only select repositories** -> select `yt-shorts-automation`.
   - Permissions -> Repository permissions -> **Actions: Read and write**.
   - Copy this token as `GH_PAT`.
3. In your GitHub repo go to **Settings -> Secrets and variables -> Actions** and add these **10 secrets**:
   - `GDRIVE_CLIENT_ID`
   - `GDRIVE_CLIENT_SECRET`
   - `GDRIVE_REFRESH_TOKEN`
   - `RAW_FOLDER_ID`
   - `PROCESSED_FOLDER_ID`
   - `READY_FOLDER_ID`
   - `GEMINI_API_KEY`
   - `GROQ_API_KEY`
   - `TELEGRAM_BOT_TOKEN`
   - `ALLOWED_TELEGRAM_USER_ID`

---

## Step 5: Deploy the Telegram Bot on Cloudflare Workers

1. Log in to [Cloudflare Dashboard](https://dash.cloudflare.com/) (Free plan).
2. Go to **Storage & Databases -> KV** -> Create a namespace named `BOT_STATE` -> copy its **Namespace ID**.
3. Put that Namespace ID into `bot/wrangler.toml` (or bind `BOT_STATE` in the Cloudflare Dashboard).
4. Deploy `bot/worker.js` (either via `cd bot && npx wrangler deploy` or by pasting `bot/worker.js` into a new Worker in the Cloudflare Dashboard).
5. In the Worker's **Settings -> Variables and Secrets**, add:
   - `TELEGRAM_BOT_TOKEN`
   - `ALLOWED_TELEGRAM_USER_ID`
   - `GDRIVE_CLIENT_ID`
   - `GDRIVE_CLIENT_SECRET`
   - `GDRIVE_REFRESH_TOKEN`
   - `RAW_FOLDER_ID`
   - `GH_PAT`
   - `GH_REPO` (format: `your-username/yt-shorts-automation`)
6. Connect Telegram to your Worker by opening this URL once in your browser:
   ```text
   https://api.telegram.org/bot<YOUR_TELEGRAM_BOT_TOKEN>/setWebhook?url=https://<YOUR_WORKER_SUBDOMAIN>.workers.dev
   ```
   You should see `{"ok":true,"result":true,"description":"Webhook was set"}`.

---

## Step 6: Use It!

1. Put a video (e.g., `Podcast_01.mp4`) and optionally its matching transcript (`Podcast_01.srt` / `.vtt` / `.json`) into Google Drive `Raw_Videos`.
2. Send `/start` to your Telegram bot.
3. Tap the video -> choose **Aspect Ratio** -> **Face Tracking** -> **Captions** -> **Start Processing**.
4. Wait a few minutes: finished Shorts + `metadata.txt` arrive in Telegram and in Drive `Ready_Shorts/Podcast_01/`, and source files move to `Processed_Videos/`.

---

## Extending Editing Features Later

All visual/audio styles are centralized in `src/config.py` (`EDITING_PRESETS`), `src/captions.py`, and `src/editor.py`:
- **Custom Fonts:** Drop `.ttf` files into `assets/fonts/` and set `font_name` in `src/config.py`.
- **Background Music:** Drop `.mp3` into `assets/music/` and set `bg_music_volume = 0.08` in your preset.
- **Watermark:** Set `watermark_text = "@YourChannel"` in `EDITING_PRESETS` inside `src/config.py`.
