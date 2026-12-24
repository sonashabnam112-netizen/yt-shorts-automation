/**
 * Cloudflare Worker: Telegram Mini App Studio (/app) + Secure API + 24/7 Webhook Bot
 *
 * Required Secrets / Vars:
 * - TELEGRAM_BOT_TOKEN
 * - ALLOWED_TELEGRAM_USER_ID
 * - GDRIVE_CLIENT_ID
 * - GDRIVE_CLIENT_SECRET
 * - GDRIVE_REFRESH_TOKEN
 * - RAW_FOLDER_ID
 * - GH_PAT (Fine-grained PAT with Actions: Read & Write + Contents: Read & Write)
 * - GH_REPO (e.g. "username/yt-shorts-automation")
 * - GH_BRANCH (optional, defaults to "main")
 * Required KV binding:
 * - BOT_STATE
 */

const PAGE_SIZE = 6;
const VIDEO_EXTS = [".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"];
const AUDIO_EXTS = [".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"];
const TRANSCRIPT_EXTS = [".json", ".vtt", ".srt", ".txt"];

const AR_CODE_MAP = { "0": "9x16", "1": "4x5", "2": "1x1", "3": "16x9" };
const FT_CODE_MAP = { "0": "single", "1": "split", "2": "off", "3": "fixed_split" };
const ST_CODE_MAP = {
  "0": "crop",
  "1": "blur",
  "2": "cards",
  "3": "glass",
  "4": "glass_ui",
  "5": "collage",
  "6": "retro_os",
  "7": "debate_glow",
  "8": "tilted_bento",
  "9": "reaction_pip",
  a: "neon_seam",
  b: "matte_square",
  c: "cinema_shutter",
  d: "white_cutout",
  e: "hook_bar",
};
const CAP_LANG_MAP = { "0": "english", "1": "hinglish", "2": "off" };
const CAP_STYLE_MAP = {
  "0": "hormozi",
  "1": "neon_green",
  "2": "gold_tier",
  "3": "red_script",
  "4": "gold_italic",
  "5": "red_callout",
  "6": "burgundy_box",
  "7": "clean_doc",
  "8": "marker_lavender",
  "9": "glide_red",
  a: "chip_yellow",
  b: "sticker",
  c: "comic_bubble",
  d: "bouncing_dot",
  e: "doodle_spark",
  f: "handwritten_wave",
  g: "decode",
  h: "baby_steps",
  i: "youshaei",
  j: "glitch_3d",
  k: "retro_3d",
  l: "beasty",
  m: "popline",
  n: "typewriter",
  p: "font_shuffle",
  q: "highlighter_box",
  r: "deep_diver",
  s: "breathe",
  t: "backdrop",
  u: "stack_cut",
  v: "pod_magenta",
  w: "crossline",
  o: "off",
};

const LABEL_AR = { "9x16": "9:16 Vertical", "4x5": "4:5 Portrait", "1x1": "1:1 Square", "16x9": "16:9 Landscape" };
const LABEL_FT = {
  single: "Single Smooth",
  split: "2-Person Split",
  fixed_split: "50/50 Fixed",
  off: "Off",
};
const LABEL_ST = {
  crop: "Full Crop",
  blur: "Blur BG",
  cards: "Warm Cards",
  glass: "Glass Clean",
  glass_ui: "Glass + Bar",
  collage: "Paper Collage",
  retro_os: "Retro OS",
  debate_glow: "Debate Glow",
  tilted_bento: "Tilted Bento",
  reaction_pip: "Reaction PiP",
  neon_seam: "Neon Seam",
  matte_square: "Matte Square",
  cinema_shutter: "Cinema Shutter",
  white_cutout: "White Cutout",
  hook_bar: "Dark Hook Bar",
};
const LABEL_CAP_STYLE = {
  hormozi: "Hormozi Bold",
  neon_green: "Neon Green",
  gold_tier: "Gold 2-Tier",
  red_script: "Red Script",
  gold_italic: "Gold Italic",
  red_callout: "Red Callout",
  burgundy_box: "Burgundy Box",
  clean_doc: "Clean Doc",
  marker_lavender: "Lavender Marker",
  glide_red: "Red Glide Pill",
  chip_yellow: "Chip Highlight",
  sticker: "Tilted Stickers",
  comic_bubble: "Comic Bubble",
  bouncing_dot: "Bouncing Dot",
  doodle_spark: "Doodle Spark",
  handwritten_wave: "Handwritten Wave",
  decode: "Decode Matrix",
  baby_steps: "Baby Steps Pink",
  youshaei: "Youshaei Mint",
  glitch_3d: "Glitch 3D",
  retro_3d: "Retro 3D",
  beasty: "Beasty Glow",
  popline: "Popline Bar",
  typewriter: "Typewriter",
  font_shuffle: "Font Shuffle",
  highlighter_box: "Highlighter Neon",
  deep_diver: "Deep Diver Bar",
  breathe: "Breathe Neon",
  backdrop: "Cinema Backdrop",
  stack_cut: "Stack Cut",
  pod_magenta: "Pod Magenta",
  crossline: "Crossline",
  off: "No Captions",
};
const CAP_PAGES = [
  [
    [{ text: "🔥 Hormozi Bold", callback_data: "cap:hormozi" }, { text: "💜 Lavender Marker", callback_data: "cap:marker_lavender" }],
    [{ text: "🔴 Red Glide Pill", callback_data: "cap:glide_red" }, { text: "🟡 Chip Highlight", callback_data: "cap:chip_yellow" }],
    [{ text: "🎨 Gold Italic", callback_data: "cap:gold_italic" }, { text: "🎞️ Cinema Backdrop", callback_data: "cap:backdrop" }],
  ],
  [
    [{ text: "🦁 Beasty Glow", callback_data: "cap:beasty" }, { text: "🟣 Popline Bar", callback_data: "cap:popline" }],
    [{ text: "📏 Deep Diver Bar", callback_data: "cap:deep_diver" }, { text: "✍️ Handwritten Wave", callback_data: "cap:handwritten_wave" }],
    [{ text: "👾 Typewriter", callback_data: "cap:typewriter" }, { text: "🕊️ Clean Doc", callback_data: "cap:clean_doc" }],
  ],
];
const LABEL_LANG = { english: "🇬🇧 English", hinglish: "🇮🇳 Hinglish", off: "🚫 Off" };

function formatCaptionLabel(session) {
  if (session.captionStyle === "off" || session.captionLang === "off") return "🚫 Off";
  return `${LABEL_LANG[session.captionLang] || "🇬🇧 English"} • ${LABEL_CAP_STYLE[session.captionStyle] || "Hormozi Bold"}`;
}

function encodeCaptionMode(session) {
  if (session.captionStyle === "off" || session.captionLang === "off") return "off";
  return `${session.captionLang || "english"}:${session.captionStyle || "hormozi"}`;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    if (request.method === "GET" && path === "/app") {
      return new Response(MINI_APP_HTML, {
        status: 200,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store",
        },
      });
    }

    if (request.method === "GET" && path === "/api/bgm_audio") {
      return handleBgmStream(request, env, url);
    }

    if (request.method === "GET") {
      return new Response("yt-shorts-telegram-bot + Mini App Studio (/app) is running.", { status: 200 });
    }

    if (request.method === "POST" && path === "/api/upload_bgm") {
      return handleUploadBgm(request, env);
    }

    if (request.method === "POST" && path.startsWith("/api/")) {
      return handleApi(request, env, path);
    }

    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    try {
      const update = await request.json();
      await handleUpdate(update, env, url.origin);
    } catch (err) {
      console.error("Webhook error:", err);
    }
    return new Response("OK", { status: 200 });
  },
};

function jsonResp(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json", "Cache-Control": "no-store" },
  });
}

async function verifyTelegramInitData(initData, botToken, allowedUserId) {
  if (!initData || !botToken) return null;
  const params = new URLSearchParams(initData);
  const hash = params.get("hash");
  if (!hash) return null;
  params.delete("hash");

  const entries = [...params.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  const checkStr = entries.map(([k, v]) => `${k}=${v}`).join("\n");

  const enc = new TextEncoder();
  const webAppKey = await crypto.subtle.importKey(
    "raw",
    enc.encode("WebAppData"),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const secretBytes = await crypto.subtle.sign("HMAC", webAppKey, enc.encode(botToken));
  const dataKey = await crypto.subtle.importKey(
    "raw",
    secretBytes,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sigBytes = await crypto.subtle.sign("HMAC", dataKey, enc.encode(checkStr));
  const hex = [...new Uint8Array(sigBytes)].map((b) => b.toString(16).padStart(2, "0")).join("");

  if (hex !== hash.toLowerCase()) return null;

  const authDate = parseInt(params.get("auth_date") || "0", 10);
  if (!authDate || Math.floor(Date.now() / 1000) - authDate > 86400) return null;

  const userRaw = params.get("user");
  if (!userRaw) return null;
  const user = JSON.parse(userRaw);
  if (!user?.id || String(user.id) !== String(allowedUserId)) return null;
  return user;
}

async function handleApi(request, env, path) {
  try {
    const body = await request.json();
    const user = await verifyTelegramInitData(body?.initData, env.TELEGRAM_BOT_TOKEN, env.ALLOWED_TELEGRAM_USER_ID);
    if (!user) {
      return jsonResp({ ok: false, error: "Unauthorized — please open Studio from /start inside Telegram." }, 401);
    }
    const uid = String(user.id);

    if (path === "/api/videos") {
      const [videos, music] = await Promise.all([fetchRawFolderVideos(env), fetchDriveMusicTracks(env)]);
      const rawPresets = await env.BOT_STATE.get(`presets:${uid}`);
      const presets = rawPresets ? JSON.parse(rawPresets) : [];
      const rawFonts = await env.BOT_STATE.get(`fonts:${uid}`);
      const fonts = rawFonts ? JSON.parse(rawFonts) : [];
      return jsonResp({ ok: true, videos, presets, fonts, music });
    }

    if (path === "/api/music") {
      const music = await fetchDriveMusicTracks(env);
      return jsonResp({ ok: true, music });
    }

    if (path === "/api/delete_bgm") {
      const fileId = String(body.fileId || "").trim();
      if (!fileId) return jsonResp({ ok: false, error: "Missing fileId" }, 400);
      const token = await getDriveAccessToken(env);
      await fetch(`https://www.googleapis.com/drive/v3/files/${encodeURIComponent(fileId)}`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ trashed: true }),
      });
      const music = await fetchDriveMusicTracks(env);
      return jsonResp({ ok: true, music });
    }

    if (path === "/api/upload_font") {
      const rawName = String(body.filename || "").trim();
      const b64 = String(body.b64 || "").trim();
      if (!rawName || !b64) return jsonResp({ ok: false, error: "Missing font file data." }, 400);
      const extMatch = rawName.toLowerCase().match(/\.(ttf|otf)$/);
      if (!extMatch) return jsonResp({ ok: false, error: "Only .ttf or .otf fonts are supported." }, 400);
      if (b64.length > 6200000) return jsonResp({ ok: false, error: "Font file too large (max 4.5 MB)." }, 400);

      const safeStem = rawName.replace(/\.(ttf|otf)$/i, "").replace(/[^A-Za-z0-9_-]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 36) || "PhoneFont";
      const ext = extMatch[1];
      const fileName = `custom_${safeStem}.${ext}`;
      const label = safeStem.replace(/[_-]+/g, " ").slice(0, 22);
      const branch = env.GH_BRANCH || "main";

      let storage = "gdrive";
      let gdriveId = "";

      // Try permanent commit into GitHub assets/fonts/ first
      if (env.GH_PAT && env.GH_REPO) {
        try {
          const ghUrl = `https://api.github.com/repos/${env.GH_REPO}/contents/assets/fonts/${fileName}`;
          const ghHeaders = {
            Authorization: `Bearer ${env.GH_PAT}`,
            Accept: "application/vnd.github+json",
            "User-Agent": "yt-shorts-telegram-bot",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
          };
          let existingSha = "";
          const chk = await fetch(`${ghUrl}?ref=${encodeURIComponent(branch)}`, { headers: ghHeaders });
          if (chk.ok) {
            const cj = await chk.json();
            existingSha = cj?.sha || "";
          }
          const putResp = await fetch(ghUrl, {
            method: "PUT",
            headers: ghHeaders,
            body: JSON.stringify({
              message: `Upload custom phone font ${fileName}`,
              content: b64,
              branch,
              ...(existingSha ? { sha: existingSha } : {}),
            }),
          });
          if (putResp.ok) storage = "github";
        } catch (e) {
          console.log("GitHub font commit fallback to Drive:", e);
        }
      }

      // Automatic Google Drive fallback if GH_PAT lacks contents:write
      if (storage !== "github") {
        const token = await getDriveAccessToken(env);
        const parentId = env.READY_FOLDER_ID || env.RAW_FOLDER_ID;
        const binStr = atob(b64);
        const bytes = new Uint8Array(binStr.length);
        for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
        const boundary = "ytfontbound_" + Date.now();
        const metaPart = JSON.stringify({ name: `ytfont__${fileName}`, parents: [parentId] });
        const enc = new TextEncoder();
        const p1 = enc.encode(`--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${metaPart}\r\n--${boundary}\r\nContent-Type: font/ttf\r\n\r\n`);
        const p2 = enc.encode(`\r\n--${boundary}--`);
        const multi = new Uint8Array(p1.length + bytes.length + p2.length);
        multi.set(p1, 0);
        multi.set(bytes, p1.length);
        multi.set(p2, p1.length + bytes.length);
        const upResp = await fetch("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name", {
          method: "POST",
          headers: {
            Authorization: `Bearer ${token}`,
            "Content-Type": `multipart/related; boundary=${boundary}`,
          },
          body: multi,
        });
        if (!upResp.ok) {
          return jsonResp({ ok: false, error: `Font upload failed: ${await upResp.text()}` }, 502);
        }
        const upJson = await upResp.json();
        gdriveId = upJson.id || "";
      }

      const rawFonts = await env.BOT_STATE.get(`fonts:${uid}`);
      let fonts = rawFonts ? JSON.parse(rawFonts) : [];
      fonts = fonts.filter((f) => f.file !== fileName);
      const fontObj = { label, file: fileName, gdriveId, storage };
      fonts.unshift(fontObj);
      fonts = fonts.slice(0, 20);
      await env.BOT_STATE.put(`fonts:${uid}`, JSON.stringify(fonts));
      return jsonResp({ ok: true, font: fontObj, fonts });
    }

    if (path === "/api/delete_font") {
      const targetFile = String(body.file || "").trim();
      const rawFonts = await env.BOT_STATE.get(`fonts:${uid}`);
      let fonts = rawFonts ? JSON.parse(rawFonts) : [];
      fonts = fonts.filter((f) => f.file !== targetFile);
      await env.BOT_STATE.put(`fonts:${uid}`, JSON.stringify(fonts));
      return jsonResp({ ok: true, fonts });
    }

    if (path === "/api/presets") {
      const rawPresets = await env.BOT_STATE.get(`presets:${uid}`);
      let presets = rawPresets ? JSON.parse(rawPresets) : [];
      if (body.action === "save" && body.preset?.name) {
        const cleanName = String(body.preset.name).trim().slice(0, 32);
        presets = presets.filter((p) => p.name !== cleanName);
        presets.unshift({ name: cleanName, cfg: body.preset.cfg || {} });
        presets = presets.slice(0, 12);
      } else if (body.action === "delete" && body.name) {
        presets = presets.filter((p) => p.name !== body.name);
      }
      await env.BOT_STATE.put(`presets:${uid}`, JSON.stringify(presets));
      return jsonResp({ ok: true, presets });
    }

    if (path === "/api/launch") {
      const cfg = body.cfg || {};
      if (!cfg.fileId) return jsonResp({ ok: false, error: "Please select a video first." }, 400);

      const branch = env.GH_BRANCH || "main";
      const url = `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/process_video.yml/dispatches`;
      const capMode = cfg.captionLang === "off" || cfg.captionStyle === "off" ? "off" : `${cfg.captionLang || "english"}:${cfg.captionStyle || "hormozi"}`;
      const runMode = cfg.runMode === "test" ? "test" : "full";

      const studioPayload = JSON.stringify({
        kx: cfg.kineticExtras ? "on" : "off",
        reveal: cfg.reveal || "none",
        corners: Number(cfg.corners || 0),
        border: cfg.border || "none",
        grade: cfg.grade || "natural",
        vfx: cfg.vfx || "none",
        cap_pos: cfg.capPos || "auto",
        cap_size: cfg.capSize || "md",
        cap_case: cfg.capCase || "auto",
        font: cfg.font || "auto",
        font_id: cfg.fontId || "",
        fbold: cfg.fBold || "auto",
        fital: cfg.fItal || "auto",
        fcol: cfg.fCol || "",
        fhl: cfg.fHl || "",
        fout: Number(cfg.fOut !== undefined ? cfg.fOut : -1),
        fout_col: cfg.fOutCol || "",
        fshad: Number(cfg.fShad !== undefined ? cfg.fShad : -1),
        fsp: Number(cfg.fSp || 0),
        wm: String(cfg.wm || "").trim().slice(0, 40),
        focus: String(cfg.focus || "").trim().slice(0, 200),
        hook: cfg.hookMode || "auto",
        hook_txt: String(cfg.hookText || "").trim().slice(0, 60),
        norm: cfg.norm !== false,
        bgm_mode: cfg.bgmMode || "off",
        bgm_vol: Number(cfg.bgmVol !== undefined ? cfg.bgmVol : 14) / 100.0,
        bgm_duck: cfg.bgmDuck !== false,
        bgm_ids: Array.isArray(cfg.bgmIds) ? cfg.bgmIds : [],
        no_black: cfg.noBlack !== false,
        fillers: cfg.fillers !== false,
        trim_sil: cfg.trimSil !== false,
        punch_pause: cfg.punchPause !== false,
        pat_int: cfg.patInt !== false,
        logos: cfg.logos || "smart_zoom",
        min_s: Number(cfg.minS || 25),
        max_s: Number(cfg.maxS || 70),
        max_c: runMode === "test" ? 1 : Number(cfg.maxC || 0),
      });

      const ghResp = await fetch(url, {
        method: "POST",
        headers: {
          Authorization: `Bearer ${env.GH_PAT}`,
          Accept: "application/vnd.github+json",
          "User-Agent": "yt-shorts-telegram-bot",
          "X-GitHub-Api-Version": "2022-11-28",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          ref: branch,
          inputs: {
            file_id: cfg.fileId,
            file_name: cfg.fileName || "",
            transcript_id: cfg.transcriptId || "",
            aspect_ratio: cfg.aspectRatio || "9x16",
            face_tracking: cfg.aspectRatio === "16x9" ? "off" : (cfg.faceTracking || "single"),
            visual_style: cfg.visualStyle || "crop",
            caption_mode: capMode,
            kinetic_extras: studioPayload,
            run_mode: runMode,
            chat_id: uid,
          },
        }),
      });

      if (!ghResp.ok) {
        const errText = await ghResp.text();
        return jsonResp({ ok: false, error: `GitHub dispatch (${ghResp.status}): ${errText.slice(0, 250)}` }, 502);
      }

      const actionsUrl = `https://github.com/${env.GH_REPO}/actions`;
      const runBadge = runMode === "test" ? "⚡ <b>Studio Quick Test Triggered!</b>" : "🚀 <b>Studio Full Run Triggered!</b>";
      const fxNotes = [
        cfg.reveal && cfg.reveal !== "none" ? `🎞️ ${cfg.reveal}` : "",
        Number(cfg.corners || 0) > 0 ? `⬜ ${cfg.corners}px corners` : "",
        cfg.grade && cfg.grade !== "natural" ? `🎨 ${cfg.grade}` : "",
        cfg.bgmMode && cfg.bgmMode !== "off" ? `🎵 BGM ${cfg.bgmMode} (${Number(cfg.bgmVol || 14)}%${cfg.bgmDuck !== false ? ", duck" : ""})` : "",
        cfg.trimSil !== false ? "⚡ 0.25s Fast Pacing" : "",
        cfg.logos && cfg.logos !== "off" ? `🧹 Clean Logos (${cfg.logos})` : "",
      ].filter(Boolean).join(" | ");

      await tgCall(env, "sendMessage", {
        chat_id: uid,
        parse_mode: "HTML",
        disable_web_page_preview: true,
        text:
          `${runBadge}\n` +
          `🎬 Video: <code>${escHtml(cfg.fileName || cfg.fileId)}</code>\n` +
          `📐 ${LABEL_AR[cfg.aspectRatio] || cfg.aspectRatio} | 👤 ${LABEL_FT[cfg.faceTracking] || cfg.faceTracking} | 🎨 ${LABEL_ST[cfg.visualStyle] || cfg.visualStyle}\n` +
          `💬 ${cfg.captionLang === "off" ? "Off" : `${LABEL_LANG[cfg.captionLang] || "EN"} • ${LABEL_CAP_STYLE[cfg.captionStyle] || cfg.captionStyle}`}` +
          (fxNotes ? `\n✨ ${fxNotes}` : "") +
          `\n\n🔗 <a href="${actionsUrl}">Track Live Progress on GitHub Actions</a>`,
      });

      return jsonResp({ ok: true, actionsUrl });
    }

    return jsonResp({ ok: false, error: "Not found" }, 404);
  } catch (err) {
    return jsonResp({ ok: false, error: err?.message || "Server error" }, 500);
  }
}

async function handleUpdate(update, env, origin) {
  const msg = update.message;
  const cb = update.callback_query;
  const userId = msg?.from?.id ?? cb?.from?.id;

  if (!userId || String(userId) !== String(env.ALLOWED_TELEGRAM_USER_ID)) {
    if (cb) await answerCallback(env, cb.id, "Unauthorized");
    return;
  }

  if (msg) {
    const chatId = msg.chat.id;
    const text = (msg.text || "").trim();
    if (text.startsWith("/start") || text.startsWith("/studio")) {
      await tgCall(env, "sendMessage", {
        chat_id: chatId,
        parse_mode: "HTML",
        text:
          "🎬 <b>YT Shorts Studio Ready!</b>\n\n" +
          "Open the Visual Studio Mini App for <b>live interactive previews</b>, universal Reveal/Rounded Corner filters, custom clip length/AI focus, and 1-tap presets:",
        reply_markup: {
          inline_keyboard: [
            [{ text: "🎬 Open YT Shorts Studio", web_app: { url: `${origin}/app` } }],
            [{ text: "📂 Quick Video List in Chat", callback_data: "act:refresh" }],
          ],
        },
      });
    } else if (text.startsWith("/videos") || text.startsWith("/list")) {
      await showVideoList(env, chatId, userId, 0, null);
    } else {
      await tgCall(env, "sendMessage", {
        chat_id: chatId,
        text: "Send /start to launch YT Shorts Studio or browse videos.",
      });
    }
    return;
  }

  if (cb) {
    const chatId = cb.message.chat.id;
    const messageId = cb.message.message_id;
    const data = cb.data || "";
    await answerCallback(env, cb.id);

    if (data === "act:refresh") {
      await showVideoList(env, chatId, userId, 0, messageId);
      return;
    }

    if (data.startsWith("pg:")) {
      const page = parseInt(data.slice(3), 10) || 0;
      await showVideoList(env, chatId, userId, page, messageId, true);
      return;
    }

    if (data.startsWith("sel:")) {
      const idx = parseInt(data.slice(4), 10);
      const listRaw = await env.BOT_STATE.get(`list:${userId}`);
      const list = listRaw ? JSON.parse(listRaw) : [];
      const item = list[idx];
      if (!item) return showVideoList(env, chatId, userId, 0, messageId);
      const session = {
        fileId: item.id,
        fileName: item.name,
        transcriptId: item.transcriptId || "",
        transcriptName: item.transcriptName || "",
        aspectRatio: "9x16",
        faceTracking: "single",
        visualStyle: "crop",
        captionLang: "english",
        captionStyle: "hormozi",
        kineticExtras: "on",
      };
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askAspectRatio(env, chatId, messageId, session);
      return;
    }

    if (data === "act:back_ar") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      await askAspectRatio(env, chatId, messageId, session);
      return;
    }

    if (data.startsWith("ar:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.aspectRatio = data.slice(3);
      if (session.aspectRatio === "16x9") {
        session.faceTracking = "off";
        await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
        await askVisualStyle(env, chatId, messageId, session);
      } else {
        await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
        await askFaceTracking(env, chatId, messageId, session);
      }
      return;
    }

    if (data === "act:back_ft") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      if (session.aspectRatio === "16x9") return askAspectRatio(env, chatId, messageId, session);
      await askFaceTracking(env, chatId, messageId, session);
      return;
    }

    if (data.startsWith("ft:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.faceTracking = data.slice(3);
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askVisualStyle(env, chatId, messageId, session);
      return;
    }

    if (data === "act:back_st") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      await askVisualStyle(env, chatId, messageId, session);
      return;
    }

    if (data.startsWith("st:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.visualStyle = data.slice(3);
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askCaptions(env, chatId, messageId, session);
      return;
    }

    if (data === "act:back_cap") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      await askCaptions(env, chatId, messageId, session, session.capPage || 0);
      return;
    }

    if (data === "act:flip_lang") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.captionLang = session.captionLang === "hinglish" ? "english" : "hinglish";
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askCaptions(env, chatId, messageId, session, session.capPage || 0);
      return;
    }

    if (data.startsWith("cpg:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      const pg = parseInt(data.slice(4), 10) || 0;
      session.capPage = pg;
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askCaptions(env, chatId, messageId, session, pg);
      return;
    }

    if (data.startsWith("cap:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.captionStyle = data.slice(4);
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askKineticExtras(env, chatId, messageId, session);
      return;
    }

    if (data.startsWith("kx:")) {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      session.kineticExtras = data.slice(3);
      await env.BOT_STATE.put(`session:${userId}`, JSON.stringify(session), { expirationTtl: 3600 });
      await askLaunchMode(env, chatId, messageId, session);
      return;
    }

    if (data === "act:cancel") {
      await env.BOT_STATE.delete(`session:${userId}`);
      await tgCall(env, "editMessageText", {
        chat_id: chatId,
        message_id: messageId,
        text: "❌ Cancelled. Send /start anytime.",
      });
      return;
    }

    if (data === "act:go_full" || data === "act:go_test" || data === "act:go") {
      const session = await getSession(env, userId);
      if (!session) return showVideoList(env, chatId, userId, 0, messageId);
      const runMode = data === "act:go_test" ? "test" : "full";
      await launchWorkflow(env, chatId, messageId, session, runMode);
      await env.BOT_STATE.delete(`session:${userId}`);
      return;
    }

    if (data.startsWith("r|")) {
      const parts = data.split("|");
      if (parts.length === 7) {
        const [, arC, ftC, stC, capPair, extraPair, fileId] = parts;
        const meta = await getDriveFileMeta(env, fileId);
        const videos = await fetchRawFolderVideos(env);
        const match = videos.find((v) => v.id === fileId);
        const session = {
          fileId,
          fileName: meta?.name || match?.name || fileId,
          transcriptId: match?.transcriptId || "",
          transcriptName: match?.transcriptName || "",
          aspectRatio: AR_CODE_MAP[arC] || "9x16",
          faceTracking: FT_CODE_MAP[ftC] || "single",
          visualStyle: ST_CODE_MAP[stC] || "crop",
          captionLang: CAP_LANG_MAP[capPair[0]] || "english",
          captionStyle: CAP_STYLE_MAP[capPair[1]] || "hormozi",
          kineticExtras: extraPair[0] === "0" ? "off" : "on",
        };
        await launchWorkflow(env, chatId, messageId, session, extraPair[1] === "1" ? "test" : "full");
      } else {
        await showVideoList(env, chatId, userId, 0, messageId);
      }
    }
  }
}

async function getSession(env, userId) {
  const raw = await env.BOT_STATE.get(`session:${userId}`);
  return raw ? JSON.parse(raw) : null;
}

async function showVideoList(env, chatId, userId, page, editMessageId, useCached = false) {
  let videos = null;
  if (useCached) {
    const cached = await env.BOT_STATE.get(`list:${userId}`);
    if (cached) videos = JSON.parse(cached);
  }
  if (!videos) {
    videos = await fetchRawFolderVideos(env);
    await env.BOT_STATE.put(`list:${userId}`, JSON.stringify(videos), { expirationTtl: 3600 });
  }

  if (!videos.length) {
    const emptyText = "📂 No videos found in your Google Drive <code>Raw_Videos</code> folder.";
    const markup = { inline_keyboard: [[{ text: "🔄 Refresh", callback_data: "act:refresh" }]] };
    await tgCall(env, editMessageId ? "editMessageText" : "sendMessage", {
      chat_id: chatId,
      ...(editMessageId ? { message_id: editMessageId } : {}),
      text: emptyText,
      parse_mode: "HTML",
      reply_markup: markup,
    });
    return;
  }

  const totalPages = Math.max(1, Math.ceil(videos.length / PAGE_SIZE));
  const safePage = Math.max(0, Math.min(page, totalPages - 1));
  const start = safePage * PAGE_SIZE;
  const slice = videos.slice(start, start + PAGE_SIZE);

  const keyboard = slice.map((v, idx) => {
    const globalIdx = start + idx;
    const badge = v.transcriptId ? "📝 " : "";
    const shortName = v.name.length > 32 ? v.name.slice(0, 29) + "..." : v.name;
    return [{ text: `🎬 ${badge}${shortName} (${formatBytes(v.size)})`, callback_data: `sel:${globalIdx}` }];
  });

  const navRow = [];
  if (safePage > 0) navRow.push({ text: "⬅️ Prev", callback_data: `pg:${safePage - 1}` });
  navRow.push({ text: "🔄 Refresh", callback_data: "act:refresh" });
  if (safePage + 1 < totalPages) navRow.push({ text: "Next ➡️", callback_data: `pg:${safePage + 1}` });
  keyboard.push(navRow);

  await tgCall(env, editMessageId ? "editMessageText" : "sendMessage", {
    chat_id: chatId,
    ...(editMessageId ? { message_id: editMessageId } : {}),
    text: `📂 <b>Select a video</b> (Page ${safePage + 1}/${totalPages})\n<i>📝 = transcript detected</i>`,
    parse_mode: "HTML",
    reply_markup: { inline_keyboard: keyboard },
  });
}

async function askAspectRatio(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>\n\n<b>Step 1/6: Aspect Ratio</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "📱 9:16 Vertical", callback_data: "ar:9x16" }, { text: "📐 4:5 Portrait", callback_data: "ar:4x5" }],
        [{ text: "⬛ 1:1 Square", callback_data: "ar:1x1" }, { text: "🖥️ 16:9 Landscape", callback_data: "ar:16x9" }],
        [{ text: "⬅️ Back", callback_data: "act:refresh" }],
      ],
    },
  });
}

async function askFaceTracking(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>\n📐 <b>${LABEL_AR[session.aspectRatio]}</b>\n\n<b>Step 2/6: Face Tracking</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "👤 Single Active Speaker", callback_data: "ft:single" }],
        [{ text: "👥 2-Person Smart Split", callback_data: "ft:split" }],
        [{ text: "✂️ 50/50 Fixed Split", callback_data: "ft:fixed_split" }],
        [{ text: "🚫 Off", callback_data: "ft:off" }],
        [{ text: "⬅️ Back", callback_data: "act:back_ar" }],
      ],
    },
  });
}

async function askVisualStyle(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>\n📐 ${LABEL_AR[session.aspectRatio]} | 👤 ${LABEL_FT[session.faceTracking]}\n\n<b>Step 3/6: Visual Style</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "🎬 Full Crop", callback_data: "st:crop" }, { text: "🌫️ Blur BG", callback_data: "st:blur" }],
        [{ text: "⚡ Dark Hook Bar", callback_data: "st:hook_bar" }, { text: "🃏 Warm Cards", callback_data: "st:cards" }],
        [{ text: "🎛️ Glass + Bar", callback_data: "st:glass_ui" }, { text: "🖼️ Reaction PiP", callback_data: "st:reaction_pip" }],
        [{ text: "🟣 Neon Seam", callback_data: "st:neon_seam" }, { text: "⚔️ Debate Glow", callback_data: "st:debate_glow" }],
        [{ text: "⬅️ Back", callback_data: "act:back_ft" }],
      ],
    },
  });
}

async function askCaptions(env, chatId, messageId, session, pageIdx = 0) {
  const safePg = Math.max(0, Math.min(pageIdx, CAP_PAGES.length - 1));
  const curLang = session.captionLang === "hinglish" ? "🇮🇳 Hinglish (Tap → EN)" : "🇬🇧 English (Tap → HI)";
  const navRow = [];
  if (safePg > 0) navRow.push({ text: "⬅️ Prev", callback_data: `cpg:${safePg - 1}` });
  navRow.push({ text: `📄 Page ${safePg + 1}/${CAP_PAGES.length}`, callback_data: "act:noop_cap" });
  if (safePg + 1 < CAP_PAGES.length) navRow.push({ text: "More ➡️", callback_data: `cpg:${safePg + 1}` });

  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>\n<b>Step 4/6: Captions (${safePg + 1}/${CAP_PAGES.length})</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: `🌐 ${curLang}`, callback_data: "act:flip_lang" }],
        ...CAP_PAGES[safePg],
        navRow,
        [{ text: "🚫 No Captions", callback_data: "cap:off" }, { text: "⬅️ Back", callback_data: "act:back_st" }],
      ],
    },
  });
}

async function askKineticExtras(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `<b>Step 5/6: Depth Intro & Quote Outro?</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "🎭 Extras ON", callback_data: "kx:on" }, { text: "⚡ Clean OFF", callback_data: "kx:off" }],
        [{ text: "⬅️ Back", callback_data: "act:back_cap" }],
      ],
    },
  });
}

async function askLaunchMode(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>\n📐 ${LABEL_AR[session.aspectRatio]} | 🎨 ${LABEL_ST[session.visualStyle]} | 💬 ${formatCaptionLabel(session)}\n\n<b>Step 6/6: Launch</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "🚀 Start Full Run", callback_data: "act:go_full" }],
        [{ text: "⚡ Quick Test Run (1 Short)", callback_data: "act:go_test" }],
        [{ text: "⬅️ Change", callback_data: "act:back_ar" }, { text: "❌ Cancel", callback_data: "act:cancel" }],
      ],
    },
  });
}

async function launchWorkflow(env, chatId, messageId, session, runMode = "full") {
  const branch = env.GH_BRANCH || "main";
  const url = `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/process_video.yml/dispatches`;
  const ghResp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_PAT}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "yt-shorts-telegram-bot",
      "X-GitHub-Api-Version": "2022-11-28",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref: branch,
      inputs: {
        file_id: session.fileId,
        file_name: session.fileName,
        transcript_id: session.transcriptId || "",
        aspect_ratio: session.aspectRatio,
        face_tracking: session.faceTracking,
        visual_style: session.visualStyle || "crop",
        caption_mode: encodeCaptionMode(session),
        kinetic_extras: session.kineticExtras || "on",
        run_mode: runMode,
        chat_id: String(chatId),
      },
    }),
  });
  if (!ghResp.ok) {
    await tgCall(env, "editMessageText", {
      chat_id: chatId,
      message_id: messageId,
      parse_mode: "HTML",
      text: `❌ GitHub dispatch failed (${ghResp.status})`,
    });
    return;
  }
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    disable_web_page_preview: true,
    text:
      `🚀 <b>Triggered!</b>\n🎬 <code>${escHtml(session.fileName)}</code>\n` +
      `🔗 <a href="https://github.com/${env.GH_REPO}/actions">Track Progress on GitHub Actions</a>`,
  });
}

async function getOrCreateBgmFolder(env, token) {
  const q = `'${env.RAW_FOLDER_ID}' in parents and mimeType = 'application/vnd.google-apps.folder' and name = 'Background_Music' and trashed = false`;
  const params = new URLSearchParams({ q, fields: "files(id,name)", pageSize: "5" });
  const resp = await fetch(`https://www.googleapis.com/drive/v3/files?${params}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (resp.ok) {
    const data = await resp.json();
    if (data.files && data.files.length) return data.files[0].id;
  }
  const cr = await fetch("https://www.googleapis.com/drive/v3/files?fields=id,name", {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      name: "Background_Music",
      mimeType: "application/vnd.google-apps.folder",
      parents: [env.RAW_FOLDER_ID],
    }),
  });
  if (!cr.ok) return env.RAW_FOLDER_ID;
  const cj = await cr.json();
  return cj.id || env.RAW_FOLDER_ID;
}

async function fetchDriveMusicTracks(env) {
  const token = await getDriveAccessToken(env);
  const qDir = `'${env.RAW_FOLDER_ID}' in parents and mimeType = 'application/vnd.google-apps.folder' and name = 'Background_Music' and trashed = false`;
  const dirResp = await fetch(`https://www.googleapis.com/drive/v3/files?${new URLSearchParams({ q: qDir, fields: "files(id)", pageSize: "3" })}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const folderIds = [env.RAW_FOLDER_ID];
  if (dirResp.ok) {
    const dj = await dirResp.json();
    if (dj.files && dj.files[0]?.id) folderIds.unshift(dj.files[0].id);
  }
  const parentClause = folderIds.map((id) => `'${id}' in parents`).join(" or ");
  const q = `(${parentClause}) and trashed = false and mimeType != 'application/vnd.google-apps.folder'`;
  const resp = await fetch(
    `https://www.googleapis.com/drive/v3/files?${new URLSearchParams({ q, orderBy: "modifiedTime desc", pageSize: "100", fields: "files(id,name,mimeType,size)" })}`,
    { headers: { Authorization: `Bearer ${token}` } }
  );
  if (!resp.ok) return [];
  const { files = [] } = await resp.json();
  const seen = new Set();
  const tracks = [];
  for (const f of files) {
    if (seen.has(f.id)) continue;
    const isAud = f.mimeType?.startsWith("audio/") || AUDIO_EXTS.includes(getExt(f.name || ""));
    if (!isAud) continue;
    seen.add(f.id);
    tracks.push({ id: f.id, name: f.name, size: Number(f.size || 0), mimeType: f.mimeType || "audio/mpeg" });
  }
  return tracks;
}

async function handleBgmStream(request, env, url) {
  const fileId = url.searchParams.get("id") || "";
  const initData = url.searchParams.get("initData") || "";
  const user = await verifyTelegramInitData(initData, env.TELEGRAM_BOT_TOKEN, env.ALLOWED_TELEGRAM_USER_ID);
  if (!user || !fileId) return new Response("Unauthorized", { status: 401 });
  const token = await getDriveAccessToken(env);
  const headers = { Authorization: `Bearer ${token}` };
  const rangeHdr = request.headers.get("Range");
  if (rangeHdr) headers["Range"] = rangeHdr;
  const gResp = await fetch(`https://www.googleapis.com/drive/v3/files/${encodeURIComponent(fileId)}?alt=media`, { headers });
  if (!gResp.ok && gResp.status !== 206) return new Response("Audio fetch failed", { status: gResp.status });
  const outHeaders = new Headers();
  outHeaders.set("Content-Type", gResp.headers.get("Content-Type") || "audio/mpeg");
  outHeaders.set("Accept-Ranges", "bytes");
  outHeaders.set("Cache-Control", "no-store");
  const cl = gResp.headers.get("Content-Length");
  if (cl) outHeaders.set("Content-Length", cl);
  const cr = gResp.headers.get("Content-Range");
  if (cr) outHeaders.set("Content-Range", cr);
  return new Response(gResp.body, { status: gResp.status, headers: outHeaders });
}

async function handleUploadBgm(request, env) {
  try {
    const ct = request.headers.get("Content-Type") || "";
    let initData = "";
    let rawName = "";
    let mimeType = "audio/mpeg";
    let bytes = null;
    if (ct.includes("multipart/form-data")) {
      const form = await request.formData();
      initData = String(form.get("initData") || "");
      const file = form.get("file");
      if (!file || typeof file === "string") return jsonResp({ ok: false, error: "No audio file provided." }, 400);
      rawName = file.name || "track.mp3";
      mimeType = file.type || "audio/mpeg";
      bytes = new Uint8Array(await file.arrayBuffer());
    } else {
      const body = await request.json();
      initData = body?.initData || "";
      rawName = String(body?.filename || "track.mp3");
      mimeType = String(body?.mimeType || "audio/mpeg");
      const b64 = String(body?.b64 || "");
      if (!b64) return jsonResp({ ok: false, error: "Missing audio payload." }, 400);
      const binStr = atob(b64);
      bytes = new Uint8Array(binStr.length);
      for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);
    }
    const user = await verifyTelegramInitData(initData, env.TELEGRAM_BOT_TOKEN, env.ALLOWED_TELEGRAM_USER_ID);
    if (!user) return jsonResp({ ok: false, error: "Unauthorized" }, 401);
    if (!AUDIO_EXTS.includes(getExt(rawName)) && !mimeType.startsWith("audio/")) {
      return jsonResp({ ok: false, error: "Supported audio: .mp3, .wav, .m4a, .aac, .ogg" }, 400);
    }
    if (bytes.byteLength > 25 * 1024 * 1024) return jsonResp({ ok: false, error: "Audio max size is 25 MB." }, 400);

    const safeName = rawName.replace(/[^A-Za-z0-9._-]+/g, "_").slice(0, 80);
    const token = await getDriveAccessToken(env);
    const bgmFolderId = await getOrCreateBgmFolder(env, token);
    const boundary = "ytbgmbound_" + Date.now();
    const metaPart = JSON.stringify({ name: safeName, parents: [bgmFolderId] });
    const enc = new TextEncoder();
    const p1 = enc.encode(`--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${metaPart}\r\n--${boundary}\r\nContent-Type: ${mimeType}\r\n\r\n`);
    const p2 = enc.encode(`\r\n--${boundary}--`);
    const multi = new Uint8Array(p1.length + bytes.length + p2.length);
    multi.set(p1, 0);
    multi.set(bytes, p1.length);
    multi.set(p2, p1.length + bytes.length);

    const upResp = await fetch("https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,mimeType,size", {
      method: "POST",
      headers: { Authorization: `Bearer ${token}`, "Content-Type": `multipart/related; boundary=${boundary}` },
      body: multi,
    });
    if (!upResp.ok) return jsonResp({ ok: false, error: `Drive upload failed: ${await upResp.text()}` }, 502);
    const tr = await upResp.json();
    const track = { id: tr.id, name: tr.name, size: Number(tr.size || bytes.byteLength), mimeType: tr.mimeType || mimeType };
    const music = await fetchDriveMusicTracks(env);
    return jsonResp({ ok: true, track, music });
  } catch (err) {
    return jsonResp({ ok: false, error: err?.message || "Audio upload error" }, 500);
  }
}

async function getDriveAccessToken(env) {
  const cached = await env.BOT_STATE.get("gdrive_access_token");
  if (cached) return cached;
  const resp = await fetch("https://oauth2.googleapis.com/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: env.GDRIVE_CLIENT_ID,
      client_secret: env.GDRIVE_CLIENT_SECRET,
      refresh_token: env.GDRIVE_REFRESH_TOKEN,
      grant_type: "refresh_token",
    }),
  });
  if (!resp.ok) throw new Error(`Google OAuth failed: ${await resp.text()}`);
  const data = await resp.json();
  await env.BOT_STATE.put("gdrive_access_token", data.access_token, { expirationTtl: 3000 });
  return data.access_token;
}

async function fetchRawFolderVideos(env) {
  const token = await getDriveAccessToken(env);
  const q = `'${env.RAW_FOLDER_ID}' in parents and trashed = false`;
  const params = new URLSearchParams({
    q,
    orderBy: "modifiedTime desc",
    pageSize: "100",
    fields: "files(id,name,mimeType,size,modifiedTime)",
  });
  const resp = await fetch(`https://www.googleapis.com/drive/v3/files?${params}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!resp.ok) throw new Error(`Drive list failed: ${await resp.text()}`);
  const { files = [] } = await resp.json();

  const transcriptsByStem = {};
  for (const f of files) {
    const ext = getExt(f.name);
    if (TRANSCRIPT_EXTS.includes(ext)) {
      const stem = getStem(f.name);
      if (!transcriptsByStem[stem] || TRANSCRIPT_EXTS.indexOf(ext) < TRANSCRIPT_EXTS.indexOf(getExt(transcriptsByStem[stem].name))) {
        transcriptsByStem[stem] = f;
      }
    }
  }
  const videos = [];
  for (const f of files) {
    if (!(f.mimeType?.startsWith("video/") || VIDEO_EXTS.includes(getExt(f.name)))) continue;
    const tx = transcriptsByStem[getStem(f.name)];
    videos.push({ id: f.id, name: f.name, size: Number(f.size || 0), transcriptId: tx ? tx.id : "", transcriptName: tx ? tx.name : "" });
  }
  return videos;
}

async function getDriveFileMeta(env, fileId) {
  const token = await getDriveAccessToken(env);
  const resp = await fetch(`https://www.googleapis.com/drive/v3/files/${fileId}?fields=id,name`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  return resp.ok ? await resp.json() : null;
}

async function tgCall(env, method, payload) {
  await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${method}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

async function answerCallback(env, callbackQueryId, text = "") {
  await tgCall(env, "answerCallbackQuery", { callback_query_id: callbackQueryId, text });
}

function getExt(filename) {
  const idx = filename.lastIndexOf(".");
  return idx >= 0 ? filename.slice(idx).toLowerCase() : "";
}
function getStem(filename) {
  const idx = filename.lastIndexOf(".");
  return (idx >= 0 ? filename.slice(0, idx) : filename).toLowerCase();
}
function formatBytes(bytes) {
  if (!bytes) return "? MB";
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)} GB` : `${Math.round(mb)} MB`;
}
function escHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/* =========================== TELEGRAM MINI APP UI (/app) =========================== */
const MINI_APP_HTML = /* html */ `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no" />
<title>YT Shorts Studio</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<link rel="preconnect" href="https://fonts.googleapis.com" />
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
<link href="https://fonts.googleapis.com/css2?family=Bebas+Neue&family=Courier+Prime:ital,wght@0,700;1,700&family=Dancing+Script:wght@700&family=JetBrains+Mono:wght@700&family=Montserrat:ital,wght@0,600;0,800;1,700&family=Noto+Sans:ital,wght@0,500;0,700;1,600&family=Playfair+Display:ital,wght@0,700;1,700&display=swap" rel="stylesheet" />
<style>
  :root {
    --bg: #0b0d14; --surface: #141824; --surface2: #1c2233; --border: rgba(255,255,255,.09);
    --text: #f8fafc; --muted: #94a3b8; --accent: #7c5cff; --accent2: #22d3ee; --pink: #ec4899; --gold: #facc15;
  }
  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  body { margin:0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); padding-bottom: 84px; }
  .sticky-stage {
    position: sticky; top: 0; z-index: 20;
    background: linear-gradient(180deg, #0b0d14 82%, rgba(11,13,20,.92) 100%);
    backdrop-filter: blur(12px);
    padding: 10px 14px 10px;
    border-bottom: 1px solid var(--border);
  }
  .stage-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; gap: 8px; }
  .brand { font-weight: 800; font-size: 14px; letter-spacing: .3px; display: flex; align-items: center; gap: 6px; }
  .badge-pill { background: var(--surface2); border: 1px solid var(--border); border-radius: 99px; padding: 3px 9px; font-size: 11px; color: var(--muted); cursor: pointer; }
  .badge-pill.active { border-color: var(--accent); color: #fff; background: rgba(124,92,255,.22); }

  .stage-wrap {
    height: 230px; display: flex; align-items: center; justify-content: center;
    background: radial-gradient(circle at 50% 25%, #191e2e 0%, #090b10 100%);
    border: 1px solid var(--border); border-radius: 14px; position: relative; overflow: hidden;
  }
  .preview-box {
    position: relative; overflow: hidden; background: #000;
    box-shadow: 0 10px 30px rgba(0,0,0,.6); transition: width .28s ease, height .28s ease, border-radius .25s ease;
    display: flex; flex-direction: column; justify-content: center; align-items: center;
  }
  /* Aspect Ratios inside 214px max height box */
  .ar-9x16 { width: 118px; height: 210px; }
  .ar-4x5  { width: 162px; height: 202px; }
  .ar-1x1  { width: 196px; height: 196px; }
  .ar-16x9 { width: 290px; height: 163px; }

  /* Simulated Studio Scene */
  .video-inner {
    position: relative; width: 100%; height: 100%; overflow: hidden;
    background: linear-gradient(145deg, #252b3d, #12151f);
    transition: border-radius .25s ease, filter .25s ease, transform .42s cubic-bezier(.4,0,.2,1);
  }
  .grade-moody { filter: contrast(1.16) saturate(0.95) brightness(0.94); }
  .grade-vintage { filter: sepia(0.28) contrast(0.94) brightness(1.03) saturate(0.85); }
  .grade-noir { filter: grayscale(1) contrast(1.28) brightness(0.96); }
  .grade-warm { filter: sepia(0.18) saturate(1.18) brightness(1.03) contrast(1.06); }
  .grade-cool { filter: hue-rotate(12deg) saturate(0.95) contrast(1.08) brightness(1.01); }
  .grade-vivid { filter: saturate(1.32) contrast(1.12); }

  /* VFX Layer */
  .vfx-overlay { position: absolute; inset: 0; pointer-events: none; z-index: 6; display: none; }
  .vfx-vig { background: radial-gradient(circle, rgba(0,0,0,0) 48%, rgba(0,0,0,.62) 100%); }
  .vfx-grain { background-image: repeating-radial-gradient(circle at 0 0, rgba(255,255,255,.045) 0, rgba(0,0,0,.045) 2px); mix-blend-mode: overlay; }
  .vfx-scan { background: repeating-linear-gradient(0deg, rgba(0,0,0,.28) 0px, rgba(0,0,0,.28) 1px, transparent 1px, transparent 3px); }
  @keyframes animKen { from { transform: scale(1); } to { transform: scale(1.09); } }
  .vfx-ken { animation: animKen 6s ease-in-out infinite alternate; }
  @keyframes animFlash { 0% { filter: brightness(2.1); } 100% { filter: brightness(1); } }
  .vfx-flash { animation: animFlash .35s ease-out both; }
  .bdr-white { box-shadow: inset 0 0 0 2.5px #f8fafc !important; }
  .bdr-gold  { box-shadow: inset 0 0 0 2.5px #facc15 !important; }
  .bdr-neon  { box-shadow: inset 0 0 0 2.5px #22d3ee !important; }

  /* Speaker Stage SVG */
  .cam-single { position: relative; width: 100%; height: 100%; overflow: hidden; }
  .cam-pan {
    display: flex; width: 200%; height: 100%;
    transition: transform .42s cubic-bezier(.45,0,.55,1);
  }
  .cam-half { width: 50%; height: 100%; display: flex; align-items: flex-end; justify-content: center; position: relative; }
  .cam-left  { background: radial-gradient(circle at 50% 35%, #2b354d, #121620 80%); }
  .cam-right { background: radial-gradient(circle at 50% 35%, #3c2c24, #141114 80%); }

  .split-stack { display: flex; flex-direction: column; width: 100%; height: 100%; gap: 2px; background: #000; }
  .ar-16x9 .split-stack { flex-direction: row; }
  .split-pane { flex: 1; position: relative; overflow: hidden; display: flex; align-items: flex-end; justify-content: center; }

  /* Visual Layout Themes */
  .st-hook_bar .video-inner { padding: 24px 0 22px; background: #000; }
  .st-cards .video-inner { padding: 14px 8px 34px; background: linear-gradient(180deg, #f6f1ea, #ebe2d5); }
  .st-cards .split-stack { background: transparent; gap: 16px; }
  .st-cards .split-pane, .st-cards .cam-single { border-radius: 10px; border: 2px solid #fff; box-shadow: 0 3px 8px rgba(0,0,0,.18); }
  .st-glass_ui .video-inner { padding: 22px 10px 30px; background: radial-gradient(circle, #352942, #120f18); }
  .st-glass_ui .split-pane, .st-glass_ui .cam-single { border-radius: 10px; border: 1px solid rgba(255,255,255,.35); }
  .st-debate_glow .video-inner { padding: 12px 10px; background: #0d0f14; }
  .st-debate_glow .split-stack { background: transparent; gap: 16px; }
  .st-debate_glow .split-pane:first-child, .st-debate_glow .cam-single { border-radius: 10px; border: 2px solid #38bdf8; box-shadow: 0 0 10px rgba(56,189,248,.45); }
  .st-debate_glow .split-pane:last-child { border-radius: 10px; border: 2px solid #f43f5e; box-shadow: 0 0 10px rgba(244,63,94,.45); }
  .st-blur .video-inner { background: radial-gradient(circle, #334155, #0f172a); display: flex; align-items: center; }
  .st-blur .cam-single, .st-blur .split-stack { height: 70%; border-radius: 4px; }

  .neon-line { position: absolute; left: 0; right: 0; top: 50%; height: 2px; background: linear-gradient(90deg, #a855f7, #f472b6, #a855f7); box-shadow: 0 0 8px #ec4899; pointer-events: none; z-index: 4; }
  .pip-box {
    position: absolute; top: 8px; right: 8px; width: 32%; height: 28%;
    border-radius: 7px; border: 1.5px solid #fff; overflow: hidden; z-index: 5;
    background: radial-gradient(circle at 50% 35%, #2b354d, #121620); display: flex; align-items: flex-end; justify-content: center;
    box-shadow: 0 4px 10px rgba(0,0,0,.6);
  }
  .hook-overlay {
    position: absolute; top: 6px; left: 6px; right: 6px; text-align: center;
    font-size: 9px; font-weight: 800; color: #fff; text-transform: uppercase;
    letter-spacing: .4px; text-shadow: 0 1px 4px #000; z-index: 8; pointer-events: none;
  }
  .hook-overlay span { color: #fde047; }
  .glass-player-bar {
    position: absolute; bottom: 5px; left: 10px; right: 10px; height: 14px; border-radius: 99px;
    background: rgba(20,20,26,.72); border: 1px solid rgba(255,255,255,.25);
    display: flex; align-items: center; gap: 5px; padding: 0 7px; z-index: 7; font-size: 7px; color: #e2e8f0;
  }
  .glass-track { flex: 1; height: 3px; border-radius: 99px; background: rgba(255,255,255,.25); overflow: hidden; }
  .glass-fill { width: 58%; height: 100%; background: linear-gradient(90deg, #facc15, #f472b6, #c084fc); }
  .wm-tag { position: absolute; bottom: 4px; right: 6px; font-size: 7px; color: rgba(255,255,255,.68); z-index: 9; font-weight: 600; }

  /* Captions Layer */
  .cap-layer {
    position: absolute; left: 4px; right: 4px; text-align: center; z-index: 8; pointer-events: none;
    display: flex; justify-content: center; align-items: center; min-height: 28px;
  }
  .cap-pos-auto { bottom: 20%; }
  .cap-pos-auto.is-split { bottom: auto; top: 50%; transform: translateY(-50%); }
  .cap-pos-top  { top: 18%; }
  .cap-pos-mid  { top: 50%; transform: translateY(-50%); }
  .cap-pos-low  { bottom: 13%; }
  .cap-sz-sm { transform: scale(.82); }
  .cap-sz-lg { transform: scale(1.18); }
  .cap-pos-mid.cap-sz-sm, .cap-pos-auto.is-split.cap-sz-sm { transform: translateY(-50%) scale(.82); }
  .cap-pos-mid.cap-sz-lg, .cap-pos-auto.is-split.cap-sz-lg { transform: translateY(-50%) scale(1.18); }

  .cap-words { display: inline-flex; flex-wrap: wrap; justify-content: center; gap: 3px; align-items: center; padding: 2px 5px; }
  .cw { font-size: 11px; font-weight: 900; color: #fff; text-shadow: 0 1px 3px #000, 1px 0 0 #000, -1px 0 0 #000; transition: all .1s; }
  .cw.act { color: #facc15; transform: scale(1.08); }
  .cs-marker_lavender .cw.act { background: #b896ff; color: #111; padding: 1px 4px; border-radius: 3px; transform: rotate(-2.5deg) scale(1.05); text-shadow: none; }
  .cs-glide_red .cw.act { background: #ef4444; color: #fff; padding: 1px 5px; border-radius: 5px; text-shadow: none; }
  .cs-chip_yellow .cw { background: #fff; color: #111; padding: 1px 4px; border-radius: 5px; text-shadow: none; font-size: 10px; }
  .cs-chip_yellow .cw.act { background: #fde047; }
  .cs-gold_italic .cw.act { color: #facc15; font-style: italic; font-family: Georgia, serif; }
  .cs-backdrop .cap-words { background: rgba(16,16,22,.82); width: 100%; border-radius: 2px; padding: 4px 6px; }
  .cs-backdrop .cw { color: #fde047; font-style: italic; font-family: Georgia, serif; font-weight: 700; }
  .cs-beasty .cap-words { transform: rotate(-2.5deg); }
  .cs-beasty .cw.act { color: #4ade80; }
  .cs-popline .cw.act { border-bottom: 2.5px solid #a855f7; color: #fff; transform: none; }
  .cs-deep_diver .cap-words { background: rgba(226,226,232,.95); border-radius: 5px; padding: 3px 6px; }
  .cs-deep_diver .cw { color: #94a3b8; text-shadow: none; font-size: 10px; }
  .cs-deep_diver .cw.done, .cs-deep_diver .cw.act { color: #111827; transform: none; }
  .cs-handwritten_wave .cw { font-family: cursive; font-weight: 700; }
  .cs-handwritten_wave .cw.act { color: #fff; border-bottom: 2px wavy #facc15; transform: none; }
  .cs-typewriter .cw { font-family: monospace; font-size: 10px; }
  .cs-typewriter .cw.act::after { content: "▌"; color: #facc15; margin-left: 1px; }
  .cs-clean_doc .cw { font-weight: 600; font-size: 10px; }
  .cs-clean_doc .cw.act { color: #fff; transform: none; }

  /* Reveal Animations */
  @keyframes animShutter { from { clip-path: inset(49% 0 49% 0); } to { clip-path: inset(0 0 0 0); } }
  @keyframes animFade { from { opacity: 0; } to { opacity: 1; } }
  @keyframes animSlide { from { transform: translateY(35%); opacity: .4; } to { transform: translateY(0); opacity: 1; } }
  @keyframes animZoomIn { from { transform: scale(1.26); opacity: .7; } to { transform: scale(1); opacity: 1; } }
  @keyframes animBlurIn { from { filter: blur(8px); opacity: .65; } to { filter: blur(0); opacity: 1; } }
  @keyframes animIris { from { clip-path: circle(6% at 50% 50%); } to { clip-path: circle(78% at 50% 50%); } }
  .rev-shutter { animation: animShutter .55s cubic-bezier(.22,1,.36,1) both; }
  .rev-fade    { animation: animFade .55s ease both; }
  .rev-slide   { animation: animSlide .45s cubic-bezier(.22,1,.36,1) both; }
  .rev-zoom_in { animation: animZoomIn .45s cubic-bezier(.22,1,.36,1) both; }
  .rev-blur_in { animation: animBlurIn .50s ease-out both; }
  .rev-iris    { animation: animIris .55s cubic-bezier(.22,1,.36,1) both; }

  /* Tabs & Form Sections */
  .tabs { display: flex; gap: 6px; padding: 10px 14px 4px; overflow-x: auto; scrollbar-width: none; }
  .tabs::-webkit-scrollbar { display: none; }
  .tab {
    flex: 0 0 auto; padding: 7px 12px; border-radius: 10px; font-size: 12px; font-weight: 600;
    background: var(--surface); border: 1px solid var(--border); color: var(--muted); cursor: pointer;
  }
  .tab.active { background: var(--accent); border-color: var(--accent); color: #fff; }
  .panel { padding: 10px 14px; display: none; }
  .panel.active { display: block; }
  .card { background: var(--surface); border: 1px solid var(--border); border-radius: 14px; padding: 12px; margin-bottom: 10px; }
  .sec-title { font-size: 11px; text-transform: uppercase; letter-spacing: .6px; color: var(--muted); font-weight: 700; margin: 0 0 8px; }
  .grid-2 { display: grid; grid-template-columns: repeat(2, 1fr); gap: 7px; }
  .grid-3 { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
  .grid-4 { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; }
  .opt {
    padding: 8px 6px; border-radius: 10px; background: var(--surface2); border: 1.5px solid transparent;
    color: var(--text); font-size: 11.5px; font-weight: 600; text-align: center; cursor: pointer;
  }
  .opt.sel { border-color: var(--accent); background: rgba(124,92,255,.18); }
  .opt small { display: block; color: var(--muted); font-weight: 400; font-size: 10px; margin-top: 2px; }

  input[type="text"], input[type="search"], input[type="number"] {
    width: 100%; background: var(--surface2); border: 1px solid var(--border); border-radius: 10px;
    padding: 9px 11px; color: #fff; font-size: 13px; outline: none;
  }
  input:focus { border-color: var(--accent); }
  .vid-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 9px 10px; border-radius: 10px; background: var(--surface2); border: 1.5px solid transparent; margin-top: 6px; cursor: pointer;
  }
  .vid-item.sel { border-color: var(--accent2); background: rgba(34,211,238,.12); }
  .vid-name { font-size: 12px; font-weight: 600; word-break: break-word; }
  .vid-meta { font-size: 10.5px; color: var(--muted); white-space: nowrap; }

  .toggle-row { display: flex; align-items: center; justify-content: space-between; padding: 6px 0; font-size: 12.5px; }
  .switch { width: 40px; height: 22px; background: var(--surface2); border-radius: 99px; position: relative; cursor: pointer; border: 1px solid var(--border); }
  .switch.on { background: var(--accent); }
  .switch::after { content: ""; position: absolute; width: 16px; height: 16px; border-radius: 50%; background: #fff; top: 2px; left: 2px; transition: transform .2s; }
  .switch.on::after { transform: translateX(18px); }

  .footer-bar {
    position: fixed; bottom: 0; left: 0; right: 0; z-index: 30;
    background: rgba(14,17,26,.95); backdrop-filter: blur(12px);
    border-top: 1px solid var(--border); padding: 10px 14px;
    display: flex; gap: 8px; align-items: center;
  }
  .btn { flex: 1; padding: 11px 10px; border: 0; border-radius: 11px; font-size: 13px; font-weight: 700; cursor: pointer; }
  .btn-test { background: var(--surface2); color: #fff; border: 1px solid var(--border); }
  .btn-go { background: linear-gradient(135deg, #7c5cff, #ec4899); color: #fff; flex: 1.4; }
  .btn:disabled { opacity: .45; cursor: not-allowed; }
  .step-nav { display: flex; gap: 8px; margin: 10px 0 6px; }
  .btn-step { flex: 1; padding: 11px 12px; border-radius: 11px; font-size: 13px; font-weight: 700; cursor: pointer; border: 1px solid var(--border); background: var(--surface2); color: #fff; }
  .btn-next { background: linear-gradient(135deg, #0ea5e9, #7c5cff); border: 0; color: #fff; }
  .swatch-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-top: 5px; }
  .sw { width: 24px; height: 24px; border-radius: 50%; border: 2px solid transparent; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; font-size: 9px; font-weight: 800; color: #fff; background: var(--surface2); }
  .sw.sel { border-color: #fff; box-shadow: 0 0 0 2px var(--accent); transform: scale(1.1); }
  .cfont-chip { display: flex; align-items: center; justify-content: space-between; gap: 6px; padding: 8px 9px; border-radius: 10px; background: var(--surface2); border: 1.5px solid transparent; font-size: 11.5px; font-weight: 600; cursor: pointer; }
  .cfont-chip.sel { border-color: var(--accent); background: rgba(124,92,255,.18); }
  .knob-wrap { display: flex; align-items: center; gap: 12px; background: var(--surface2); padding: 10px 12px; border-radius: 12px; border: 1px solid var(--border); margin-top: 8px; }
  .knob-svg { width: 52px; height: 52px; flex: 0 0 52px; }
  input[type="range"] { width: 100%; accent-color: var(--accent2); cursor: pointer; }
  .bgm-item { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 10px; border-radius: 10px; background: var(--surface2); border: 1.5px solid transparent; margin-top: 6px; cursor: pointer; }
  .bgm-item.sel { border-color: var(--accent2); background: rgba(34,211,238,.12); }
  .play-btn { width: 28px; height: 28px; border-radius: 50%; border: 0; background: var(--accent); color: #fff; font-size: 11px; font-weight: 700; cursor: pointer; flex: 0 0 28px; display: inline-flex; align-items: center; justify-content: center; }
  .play-btn.playing { background: var(--pink); }
  .toast { position: fixed; top: 12px; left: 50%; transform: translateX(-50%); background: #1e293b; color: #fff; border: 1px solid var(--accent2); padding: 8px 14px; border-radius: 99px; font-size: 12px; z-index: 50; display: none; }
</style>
</head>
<body>
<div id="toast" class="toast"></div>

<div class="sticky-stage">
  <div class="stage-bar">
    <div class="brand">🎬 YT Shorts Studio</div>
    <div style="display:flex;gap:5px;flex-wrap:wrap">
      <button id="btnModeSplit" class="badge-pill" onclick="toggleSimView()">👥 View: Single</button>
      <button class="badge-pill" onclick="replayReveal()">▶ Replay Reveal</button>
    </div>
  </div>
  <div class="stage-wrap">
    <div id="previewBox" class="preview-box ar-9x16">
      <div id="videoInner" class="video-inner">
        <div id="stageContent" class="cam-single"></div>
        <div id="pipOverlay" class="pip-box" style="display:none"></div>
        <div id="neonLine" class="neon-line" style="display:none"></div>
        <div id="vfxOverlay" class="vfx-overlay"></div>
        <div id="hookOverlay" class="hook-overlay" style="display:none">HOW POLICE <span>INTERROGATED</span> HIM</div>
        <div id="glassBar" class="glass-player-bar" style="display:none">
          <span>▶</span><div class="glass-track"><div class="glass-fill"></div></div><span>0:24/0:52</span>
        </div>
        <div id="wmOverlay" class="wm-tag"></div>
        <div id="capLayer" class="cap-layer cap-pos-auto"><div id="capWords" class="cap-words"></div></div>
      </div>
    </div>
  </div>
</div>

<div class="tabs">
  <div class="tab active" onclick="openTab(0)">🎥 Video & AI</div>
  <div class="tab" onclick="openTab(1)">✨ Frame & FX</div>
  <div class="tab" onclick="openTab(2)">🔤 Fonts & Caps</div>
  <div class="tab" onclick="openTab(3)">🎵 BGM & Presets</div>
</div>

<!-- TAB 0: VIDEO & AI -->
<div class="panel active" id="tab0">
  <div class="card">
    <p class="sec-title">1. Source Video (Google Drive Raw_Videos)</p>
    <input type="search" id="vidSearch" placeholder="🔍 Search Drive videos..." oninput="renderVideos()" />
    <div id="vidList" style="max-height:190px;overflow-y:auto;margin-top:4px"><div style="font-size:12px;color:var(--muted);padding:10px 2px">Loading videos...</div></div>
    <div id="vidPickedBar" style="display:none;margin-top:8px;padding:7px 10px;border-radius:9px;background:rgba(34,211,238,.12);border:1px solid rgba(34,211,238,.35);font-size:11.5px;color:#67e8f9"></div>
  </div>
  <div class="card">
    <p class="sec-title">2. Clip Duration & Count</p>
    <div class="grid-3" id="durOpts">
      <div class="opt" onclick="setDur(20,42,this)">⚡ Snappy<small>20–42s</small></div>
      <div class="opt sel" onclick="setDur(25,70,this)">🎯 Balanced<small>25–70s</small></div>
      <div class="opt" onclick="setDur(45,95,this)">📖 Story<small>45–95s</small></div>
    </div>
    <div class="grid-4" style="margin-top:8px" id="maxCOpts">
      <div class="opt sel" onclick="setMaxC(0,this)">Auto All</div>
      <div class="opt" onclick="setMaxC(3,this)">Top 3</div>
      <div class="opt" onclick="setMaxC(5,this)">Top 5</div>
      <div class="opt" onclick="setMaxC(8,this)">Top 8</div>
    </div>
    <p class="sec-title" style="margin-top:10px">AI Topic / Hook Focus (Optional)</p>
    <input type="text" id="focusInp" placeholder="e.g. Only pick intense story or controversial answers" oninput="cfg.focus=this.value" />
  </div>
  <div class="step-nav">
    <button class="btn-step btn-next" id="btnNext0" onclick="openTab(1)">Next: Frame & Effects →</button>
  </div>
</div>

<!-- TAB 1: FRAME, REVEAL, CORNERS, VFX, TRACKING & STYLE -->
<div class="panel" id="tab1">
  <div class="card">
    <p class="sec-title">Aspect Ratio (Works With All Filters Below)</p>
    <div class="grid-4" id="arOpts">
      <div class="opt sel" onclick="setKey('aspectRatio','9x16',this)">📱 9:16<small>Shorts</small></div>
      <div class="opt" onclick="setKey('aspectRatio','4x5',this)">📐 4:5<small>Feed</small></div>
      <div class="opt" onclick="setKey('aspectRatio','1x1',this)">⬛ 1:1<small>Square</small></div>
      <div class="opt" onclick="setKey('aspectRatio','16x9',this)">🖥️ 16:9<small>Wide</small></div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Universal Filters & Effects (Any Aspect Ratio)</p>
    <div style="font-size:11px;color:var(--muted);margin-bottom:5px">🎞️ Intro Reveal Effect (7)</div>
    <div class="grid-4" id="revOpts">
      <div class="opt sel" onclick="setKey('reveal','none',this,true)">Instant</div>
      <div class="opt" onclick="setKey('reveal','shutter',this,true)">Shutter</div>
      <div class="opt" onclick="setKey('reveal','slide',this,true)">Slide Up</div>
      <div class="opt" onclick="setKey('reveal','fade',this,true)">Fade In</div>
      <div class="opt" onclick="setKey('reveal','zoom_in',this,true)">Zoom Punch</div>
      <div class="opt" onclick="setKey('reveal','blur_in',this,true)">Blur Focus</div>
      <div class="opt" onclick="setKey('reveal','iris',this,true)">Iris Circle</div>
    </div>
    <div style="font-size:11px;color:var(--muted);margin:9px 0 5px">✨ Motion & Cinema VFX</div>
    <div class="grid-4" id="vfxOpts">
      <div class="opt sel" onclick="setKey('vfx','none',this)">None</div>
      <div class="opt" onclick="setKey('vfx','vignette',this)">Vignette</div>
      <div class="opt" onclick="setKey('vfx','grain',this)">Film Grain</div>
      <div class="opt" onclick="setKey('vfx','cinema_fx',this)">Vig + Grain</div>
      <div class="opt" onclick="setKey('vfx','ken_burns',this)">Slow Zoom</div>
      <div class="opt" onclick="setKey('vfx','beat_flash',this)">Intro Flash</div>
      <div class="opt" onclick="setKey('vfx','scanlines',this)">CRT Scan</div>
    </div>
    <div style="font-size:11px;color:var(--muted);margin:9px 0 5px">🟦 Rounded Frame Corners & Border Ring</div>
    <div class="grid-4" id="crnOpts">
      <div class="opt sel" onclick="setKey('corners',0,this)">Sharp 0</div>
      <div class="opt" onclick="setKey('corners',20,this)">Subtle 20</div>
      <div class="opt" onclick="setKey('corners',34,this)">Soft 34</div>
      <div class="opt" onclick="setKey('corners',54,this)">Pill 54</div>
    </div>
    <div class="grid-4" style="margin-top:6px" id="bdrOpts">
      <div class="opt sel" onclick="setKey('border','none',this)">No Border</div>
      <div class="opt" onclick="setKey('border','white',this)">⬜ White</div>
      <div class="opt" onclick="setKey('border','gold',this)">🟨 Gold</div>
      <div class="opt" onclick="setKey('border','neon',this)">🟦 Neon</div>
    </div>
    <div style="font-size:11px;color:var(--muted);margin:9px 0 5px">🎨 Color Grade / LUT (7)</div>
    <div class="grid-4" id="grdOpts">
      <div class="opt sel" onclick="setKey('grade','natural',this)">Natural</div>
      <div class="opt" onclick="setKey('grade','moody',this)">Moody</div>
      <div class="opt" onclick="setKey('grade','vintage',this)">Vintage</div>
      <div class="opt" onclick="setKey('grade','noir',this)">B&W Noir</div>
      <div class="opt" onclick="setKey('grade','warm',this)">Warm Sun</div>
      <div class="opt" onclick="setKey('grade','cool',this)">Cool Tech</div>
      <div class="opt" onclick="setKey('grade','vivid',this)">Vivid Pop</div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Face Tracking & Layout Style</p>
    <div class="grid-4" id="ftOpts">
      <div class="opt sel" onclick="setKey('faceTracking','single',this)">👤 Single<small>Smooth</small></div>
      <div class="opt" onclick="setKey('faceTracking','split',this)">👥 Smart<small>Split</small></div>
      <div class="opt" onclick="setKey('faceTracking','fixed_split',this)">✂️ 50/50<small>Fixed</small></div>
      <div class="opt" onclick="setKey('faceTracking','off',this)">🚫 Off<small>Static</small></div>
    </div>
    <div class="grid-2" style="margin-top:8px" id="stOpts">
      <div class="opt sel" onclick="setKey('visualStyle','crop',this)">🎬 Full Crop</div>
      <div class="opt" onclick="setKey('visualStyle','blur',this)">🌫️ Blur BG</div>
      <div class="opt" onclick="setKey('visualStyle','hook_bar',this)">⚡ Dark Hook Bar</div>
      <div class="opt" onclick="setKey('visualStyle','cards',this)">🃏 Warm Cards</div>
      <div class="opt" onclick="setKey('visualStyle','glass_ui',this)">🎛️ Glass + Bar</div>
      <div class="opt" onclick="setKey('visualStyle','reaction_pip',this)">🖼️ Reaction PiP</div>
      <div class="opt" onclick="setKey('visualStyle','neon_seam',this)">🟣 Neon Seam</div>
      <div class="opt" onclick="setKey('visualStyle','debate_glow',this)">⚔️ Debate Glow</div>
    </div>
  </div>
  <div class="step-nav">
    <button class="btn-step" onclick="openTab(0)">← Back</button>
    <button class="btn-step btn-next" onclick="openTab(2)">Next: Fonts & Captions →</button>
  </div>
</div>

<!-- TAB 2: FONTS, FONT UPLOAD & CAPTIONS -->
<div class="panel" id="tab2">
  <div class="card">
    <p class="sec-title">Language & Caption Style</p>
    <div class="grid-3" id="langOpts">
      <div class="opt sel" onclick="setKey('captionLang','english',this)">🇬🇧 English</div>
      <div class="opt" onclick="setKey('captionLang','hinglish',this)">🇮🇳 Hinglish</div>
      <div class="opt" onclick="setKey('captionLang','off',this)">🚫 Off</div>
    </div>
    <div class="grid-2" style="margin-top:8px" id="capOpts">
      <div class="opt sel" onclick="setKey('captionStyle','hormozi',this)">🔥 Hormozi Bold</div>
      <div class="opt" onclick="setKey('captionStyle','marker_lavender',this)">💜 Lavender Marker</div>
      <div class="opt" onclick="setKey('captionStyle','glide_red',this)">🔴 Red Glide Pill</div>
      <div class="opt" onclick="setKey('captionStyle','chip_yellow',this)">🟡 Chip Highlight</div>
      <div class="opt" onclick="setKey('captionStyle','gold_italic',this)">🎨 Gold Italic</div>
      <div class="opt" onclick="setKey('captionStyle','backdrop',this)">🎞️ Cinema Backdrop</div>
      <div class="opt" onclick="setKey('captionStyle','beasty',this)">🦁 Beasty Glow</div>
      <div class="opt" onclick="setKey('captionStyle','popline',this)">🟣 Popline Bar</div>
      <div class="opt" onclick="setKey('captionStyle','deep_diver',this)">📏 Deep Diver</div>
      <div class="opt" onclick="setKey('captionStyle','handwritten_wave',this)">✍️ Handwritten</div>
      <div class="opt" onclick="setKey('captionStyle','typewriter',this)">👾 Typewriter</div>
      <div class="opt" onclick="setKey('captionStyle','clean_doc',this)">🕊️ Clean Minimal</div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Font Picker & Phone Font Upload (.ttf / .otf)</p>
    <div class="grid-2" id="fontOpts">
      <div class="opt sel" onclick="setFont('auto','',this)">✨ Auto Default</div>
      <div class="opt" style="font-family:Montserrat,sans-serif" onclick="setFont('montserrat','',this)">Montserrat</div>
      <div class="opt" style="font-family:'Bebas Neue',sans-serif;letter-spacing:.8px" onclick="setFont('bebas','',this)">BEBAS NEUE</div>
      <div class="opt" style="font-family:'Playfair Display',serif;font-style:italic" onclick="setFont('playfair','',this)">Playfair Serif</div>
      <div class="opt" style="font-family:'Dancing Script',cursive;font-size:13px" onclick="setFont('dancing','',this)">Dancing Script</div>
      <div class="opt" style="font-family:'Courier Prime',monospace" onclick="setFont('courier','',this)">Courier Prime</div>
      <div class="opt" style="font-family:'JetBrains Mono',monospace" onclick="setFont('jetbrains','',this)">JetBrains Mono</div>
      <div class="opt" style="font-family:'Noto Sans',sans-serif" onclick="setFont('noto','',this)">Noto Clean</div>
    </div>
    <div id="customFontsList" class="grid-2" style="margin-top:6px"></div>
    <input type="file" id="fontFileInp" accept=".ttf,.otf" style="display:none" onchange="uploadPhoneFont(this)" />
    <button id="btnUpFont" class="btn-step" style="width:100%;margin-top:8px;border:1px dashed var(--accent2);color:#67e8f9" onclick="document.getElementById('fontFileInp').click()">📤 Upload Font From Phone (.ttf / .otf)</button>
  </div>
  <div class="card">
    <p class="sec-title">Font Studio Controls (Live Preview)</p>
    <div style="font-size:11px;color:var(--muted);margin-bottom:4px">Weight & Italic</div>
    <div class="grid-3" id="fboldOpts">
      <div class="opt sel" onclick="setKey('fBold','auto',this)">Auto Wt</div>
      <div class="opt" onclick="setKey('fBold','on',this)">Bold</div>
      <div class="opt" onclick="setKey('fBold','off',this)">Regular</div>
    </div>
    <div class="grid-3" style="margin-top:6px" id="fitalOpts">
      <div class="opt sel" onclick="setKey('fItal','auto',this)">Auto Style</div>
      <div class="opt" onclick="setKey('fItal','on',this)"><i>Italic</i></div>
      <div class="opt" onclick="setKey('fItal','off',this)">Normal</div>
    </div>
    <div style="font-size:11px;color:var(--muted);margin:9px 0 4px">Text Color & Highlight Color</div>
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
      <span style="font-size:11px;color:var(--muted)">Text:</span>
      <div class="swatch-row" id="fcolSw">
        <div class="sw sel" onclick="setSw('fCol','',this)">Auto</div>
        <div class="sw" style="background:#ffffff" onclick="setSw('fCol','#ffffff',this)"></div>
        <div class="sw" style="background:#facc15" onclick="setSw('fCol','#facc15',this)"></div>
        <div class="sw" style="background:#4ade80" onclick="setSw('fCol','#4ade80',this)"></div>
        <div class="sw" style="background:#38bdf8" onclick="setSw('fCol','#38bdf8',this)"></div>
        <div class="sw" style="background:#f472b6" onclick="setSw('fCol','#f472b6',this)"></div>
        <div class="sw" style="background:#111827" onclick="setSw('fCol','#111827',this)"></div>
        <input type="color" id="fcolPick" value="#ffffff" style="width:24px;height:24px;padding:0;border:0;background:transparent" oninput="cfg.fCol=this.value;renderPreview()" />
      </div>
    </div>
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:6px">
      <span style="font-size:11px;color:var(--muted)">Active:</span>
      <div class="swatch-row" id="fhlSw">
        <div class="sw sel" onclick="setSw('fHl','',this)">Auto</div>
        <div class="sw" style="background:#facc15" onclick="setSw('fHl','#facc15',this)"></div>
        <div class="sw" style="background:#22d3ee" onclick="setSw('fHl','#22d3ee',this)"></div>
        <div class="sw" style="background:#4ade80" onclick="setSw('fHl','#4ade80',this)"></div>
        <div class="sw" style="background:#ec4899" onclick="setSw('fHl','#ec4899',this)"></div>
        <div class="sw" style="background:#ef4444" onclick="setSw('fHl','#ef4444',this)"></div>
        <div class="sw" style="background:#a855f7" onclick="setSw('fHl','#a855f7',this)"></div>
        <input type="color" id="fhlPick" value="#facc15" style="width:24px;height:24px;padding:0;border:0;background:transparent" oninput="cfg.fHl=this.value;renderPreview()" />
      </div>
    </div>
    <div style="font-size:11px;color:var(--muted);margin:9px 0 4px">Stroke Outline, Shadow & Tracking</div>
    <div class="grid-4" id="foutOpts">
      <div class="opt sel" onclick="setKey('fOut',-1,this)">Auto Out</div>
      <div class="opt" onclick="setKey('fOut',0,this)">No Stroke</div>
      <div class="opt" onclick="setKey('fOut',3,this)">Thin 3px</div>
      <div class="opt" onclick="setKey('fOut',7,this)">Heavy 7px</div>
    </div>
    <div class="grid-4" style="margin-top:6px" id="fshadOpts">
      <div class="opt sel" onclick="setKey('fShad',-1,this)">Auto Shad</div>
      <div class="opt" onclick="setKey('fShad',0,this)">Flat 0</div>
      <div class="opt" onclick="setKey('fShad',2,this)">Soft 2</div>
      <div class="opt" onclick="setKey('fShad',5,this)">Deep 5</div>
    </div>
    <div class="grid-4" style="margin-top:6px" id="fspOpts">
      <div class="opt" onclick="setKey('fSp',-1,this)">Tight -1</div>
      <div class="opt sel" onclick="setKey('fSp',0,this)">Normal 0</div>
      <div class="opt" onclick="setKey('fSp',2.5,this)">Wide +2.5</div>
      <div class="opt" onclick="setKey('fSp',5,this)">Ultra +5</div>
    </div>
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:7px">
      <span style="font-size:11px;color:var(--muted)">Stroke Color:</span>
      <div class="swatch-row" id="foutColSw">
        <div class="sw sel" onclick="setSw('fOutCol','',this)">Auto</div>
        <div class="sw" style="background:#000000" onclick="setSw('fOutCol','#000000',this)"></div>
        <div class="sw" style="background:#ffffff" onclick="setSw('fOutCol','#ffffff',this)"></div>
        <div class="sw" style="background:#1e1b4b" onclick="setSw('fOutCol','#1e1b4b',this)"></div>
        <div class="sw" style="background:#7c3aed" onclick="setSw('fOutCol','#7c3aed',this)"></div>
      </div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Caption Position, Size & Case</p>
    <div class="grid-4" id="cposOpts">
      <div class="opt sel" onclick="setKey('capPos','auto',this)">Auto</div>
      <div class="opt" onclick="setKey('capPos','top',this)">Top</div>
      <div class="opt" onclick="setKey('capPos','mid',this)">Middle</div>
      <div class="opt" onclick="setKey('capPos','low',this)">Lower</div>
    </div>
    <div class="grid-3" style="margin-top:7px" id="cszOpts">
      <div class="opt" onclick="setKey('capSize','sm',this)">Small</div>
      <div class="opt sel" onclick="setKey('capSize','md',this)">Medium</div>
      <div class="opt" onclick="setKey('capSize','lg',this)">Large</div>
    </div>
    <div class="grid-3" style="margin-top:7px" id="ccaseOpts">
      <div class="opt sel" onclick="setKey('capCase','auto',this)">Auto Case</div>
      <div class="opt" onclick="setKey('capCase','upper',this)">UPPERCASE</div>
      <div class="opt" onclick="setKey('capCase','lower',this)">lowercase</div>
    </div>
  </div>
  <div class="step-nav">
    <button class="btn-step" onclick="openTab(1)">← Back</button>
    <button class="btn-step btn-next" onclick="openTab(3)">Next: Music & Presets →</button>
  </div>
</div>

<!-- TAB 3: BACKGROUND MUSIC, HOOK, BRANDING & PRESETS -->
<div class="panel" id="tab3">
  <div class="card">
    <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px">
      <p class="sec-title" style="margin:0">🎵 Background Music & Smart Ducking</p>
      <button class="badge-pill" onclick="refreshBgmList()">🔄 Refresh Drive</button>
    </div>
    <div class="grid-3" id="bgmModeOpts">
      <div class="opt sel" onclick="setBgmMode('off',this)">🚫 Off<small>No Music</small></div>
      <div class="opt" onclick="setBgmMode('same',this)">🔒 Same Track<small>All Clips</small></div>
      <div class="opt" onclick="setBgmMode('rotate',this)">🔀 Rotate<small>Per Clip</small></div>
    </div>
    <div id="bgmSettingsWrap" style="display:none;margin-top:8px">
      <div class="knob-wrap">
        <svg class="knob-svg" viewBox="0 0 60 60">
          <circle cx="30" cy="30" r="23" fill="none" stroke="rgba(255,255,255,.12)" stroke-width="6"></circle>
          <circle id="knobArc" cx="30" cy="30" r="23" fill="none" stroke="#22d3ee" stroke-width="6" stroke-linecap="round" stroke-dasharray="144.5" stroke-dashoffset="104" transform="rotate(-90 30 30)"></circle>
          <text id="knobTxt" x="30" y="34" text-anchor="middle" fill="#fff" font-size="11" font-weight="800">14%</text>
        </svg>
        <div style="flex:1">
          <div style="display:flex;justify-content:space-between;font-size:11.5px;font-weight:700;margin-bottom:4px">
            <span>🎚️ BGM Volume Knob</span><span id="bgmVolLbl" style="color:var(--accent2)">14%</span>
          </div>
          <input type="range" id="bgmVolRange" min="2" max="50" value="14" oninput="setBgmVol(this.value)" />
          <div style="font-size:10px;color:var(--muted);margin-top:2px" id="bgmHintTxt">Same track plays across every clip of this podcast run.</div>
        </div>
      </div>
      <div class="toggle-row" style="margin-top:6px">
        <span>🎙️ Auto-Duck Music (Lowers When Speaker Talks)</span>
        <div id="swBgmDuck" class="switch on" onclick="toggleBool('bgmDuck','swBgmDuck')"></div>
      </div>
      <audio id="bgmAudioEl" preload="none" style="display:none"></audio>
      <div id="bgmNowPlaying" style="display:none;margin-top:6px;padding:7px 10px;border-radius:9px;background:rgba(124,92,255,.16);border:1px solid rgba(124,92,255,.4);font-size:11.5px;justify-content:space-between;align-items:center">
        <span id="bgmNowTxt">▶ Playing...</span>
        <button class="badge-pill" onclick="stopBgmAudio()">⏹ Stop</button>
      </div>
      <div id="bgmList" style="max-height:175px;overflow-y:auto;margin-top:6px">
        <div style="font-size:11.5px;color:var(--muted);padding:6px">No music in Drive Background_Music folder yet. Upload below!</div>
      </div>
      <input type="file" id="bgmFileInp" accept=".mp3,.wav,.m4a,.aac,.ogg,.flac,audio/*" style="display:none" onchange="uploadPhoneBgm(this)" />
      <button id="btnUpBgm" class="btn-step" style="width:100%;margin-top:8px;border:1px dashed var(--accent2);color:#67e8f9" onclick="document.getElementById('bgmFileInp').click()">📤 Upload Music From Phone (Saves to Drive)</button>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">⚡ Viral Retention, Pacing &amp; Logo Clean</p>
    <div class="toggle-row">
      <span>🎯 Frame 0 Face + Question (No Black Frame)</span>
      <div id="swNoBlack" class="switch on" onclick="toggleBool('noBlack','swNoBlack')"></div>
    </div>
    <div class="toggle-row">
      <span>✂️ Cut Silences &gt;0.25s + Tight Loop End</span>
      <div id="swTrimSil" class="switch on" onclick="toggleBool('trimSil','swTrimSil')"></div>
    </div>
    <div class="toggle-row">
      <span>🗣️ Remove uh / ah / like / yeah (Audio + Text)</span>
      <div id="swFillers" class="switch on" onclick="toggleBool('fillers','swFillers')"></div>
    </div>
    <div class="toggle-row">
      <span>⏸️ 0.45s Beat Pause Before Punchline</span>
      <div id="swPunch" class="switch on" onclick="toggleBool('punchPause','swPunch')"></div>
    </div>
    <div class="toggle-row">
      <span>🔄 2.5s Zoom Pattern Interrupts</span>
      <div id="swPatInt" class="switch on" onclick="toggleBool('patInt','swPatInt')"></div>
    </div>
    <p class="sec-title" style="margin-top:8px">Sponsor Logos &amp; Bottom Banner Cleanup</p>
    <div class="grid-3" id="logoOpts">
      <div class="opt sel" onclick="setKey('logos','smart_zoom',this)">Smart Zoom Crop</div>
      <div class="opt" onclick="setKey('logos','blur_zones',this)">Blur Corners/Bar</div>
      <div class="opt" onclick="setKey('logos','off',this)">Keep Original</div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Hook Header, Watermark & Audio</p>
    <div class="grid-4" id="hkOpts">
      <div class="opt sel" onclick="setKey('hookMode','auto',this)">Hook Auto</div>
      <div class="opt" onclick="setKey('hookMode','on',this)">Always On</div>
      <div class="opt" onclick="setKey('hookMode','custom',this)">Custom</div>
      <div class="opt" onclick="setKey('hookMode','off',this)">Off</div>
    </div>
    <input type="text" id="hkTxt" placeholder="Custom top hook text (if Custom selected)" style="margin-top:7px;display:none" oninput="cfg.hookText=this.value;renderPreview()" />
    <input type="text" id="wmInp" placeholder="@Watermark (optional, e.g. @YourChannel)" style="margin-top:7px" oninput="cfg.wm=this.value;renderPreview()" />
    <div class="toggle-row" style="margin-top:6px">
      <span>🎭 Depth Intro + Quote Outro</span>
      <div id="swKx" class="switch on" onclick="toggleBool('kineticExtras','swKx')"></div>
    </div>
    <div class="toggle-row">
      <span>🎚️ Broadcast Audio Normalize (-14 LUFS)</span>
      <div id="swNorm" class="switch on" onclick="toggleBool('norm','swNorm')"></div>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Save Current Setup as 1-Tap Preset</p>
    <div style="display:flex;gap:6px">
      <input type="text" id="presetName" placeholder="e.g. My Viral Podcast Look" />
      <button class="btn btn-go" style="flex:0 0 90px" onclick="savePreset()">💾 Save</button>
    </div>
  </div>
  <div class="card">
    <p class="sec-title">Your Saved Presets</p>
    <div id="presetList"><div style="font-size:12px;color:var(--muted)">No saved presets yet.</div></div>
  </div>
  <div class="step-nav">
    <button class="btn-step" onclick="openTab(2)">← Back to Fonts & Captions</button>
  </div>
</div>

<div class="footer-bar">
  <button class="btn btn-test" id="btnTest" onclick="launch('test')" disabled>⚡ Quick Test (1)</button>
  <button class="btn btn-go" id="btnFull" onclick="launch('full')" disabled>🚀 Start Full Run</button>
</div>

<script>
const tg = window.Telegram?.WebApp;
if (tg) { tg.ready(); tg.expand(); }

let videos = [];
let presets = [];
let customFonts = [];
let musicTracks = [];
let playingBgmId = "";
let loadedFontMap = {};
let simForceSplit = false;
let simSpeakerRight = false;
let capTick = 0;

const FONT_CSS_MAP = {
  auto: "",
  montserrat: "'Montserrat', sans-serif",
  bebas: "'Bebas Neue', sans-serif",
  playfair: "'Playfair Display', serif",
  dancing: "'Dancing Script', cursive",
  courier: "'Courier Prime', monospace",
  jetbrains: "'JetBrains Mono', monospace",
  noto: "'Noto Sans', sans-serif"
};

const cfg = {
  fileId: "", fileName: "", transcriptId: "",
  aspectRatio: "9x16", faceTracking: "single", visualStyle: "crop",
  reveal: "none", corners: 0, border: "none", grade: "natural", vfx: "none",
  captionLang: "english", captionStyle: "hormozi",
  capPos: "auto", capSize: "md", capCase: "auto",
  font: "auto", fontId: "",
  fBold: "auto", fItal: "auto", fCol: "", fHl: "", fOut: -1, fOutCol: "", fShad: -1, fSp: 0,
  hookMode: "auto", hookText: "", wm: "",
  kineticExtras: true, norm: true,
  noBlack: true, fillers: true, trimSil: true, punchPause: true, patInt: true, logos: "smart_zoom",
  bgmMode: "off", bgmVol: 14, bgmDuck: true, bgmIds: [],
  minS: 25, maxS: 70, maxC: 0, focus: ""
};

const SVG_HOST = '<svg viewBox="0 0 60 80" width="76%" height="84%"><ellipse cx="30" cy="78" rx="22" ry="20" fill="#1e293b"/><circle cx="30" cy="30" r="14" fill="#e2b49a"/><path d="M16 27 C16 14 44 14 44 27 C42 20 18 20 16 27Z" fill="#1e293b"/><rect x="44" y="42" width="12" height="5" rx="2" fill="#0f172a"/><rect x="40" y="40" width="6" height="9" rx="3" fill="#475569"/></svg>';
const SVG_GUEST = '<svg viewBox="0 0 60 80" width="76%" height="84%"><ellipse cx="30" cy="78" rx="22" ry="20" fill="#0f172a"/><ellipse cx="30" cy="78" rx="8" ry="18" fill="#f472b6" opacity=".55"/><circle cx="30" cy="30" r="14" fill="#d9a58b"/><path d="M17 24 C20 17 40 17 43 24 Z" fill="#cbd5e1"/><rect x="6" y="42" width="12" height="5" rx="2" fill="#0f172a"/><rect x="15" y="40" width="6" height="9" rx="3" fill="#475569"/></svg>';

function hEsc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.style.display = "block";
  setTimeout(() => { t.style.display = "none"; }, 2800);
}

function openTab(idx) {
  document.querySelectorAll(".tab").forEach((t, i) => t.classList.toggle("active", i === idx));
  document.querySelectorAll(".panel").forEach((p, i) => p.classList.toggle("active", i === idx));
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function selInParent(el) {
  if (!el || !el.parentElement) return;
  [...el.parentElement.children].forEach(c => c.classList.remove("sel"));
  el.classList.add("sel");
}

function setKey(k, v, el, replay = false) {
  cfg[k] = v;
  selInParent(el);
  if (k === "hookMode") {
    document.getElementById("hkTxt").style.display = v === "custom" ? "block" : "none";
  }
  renderPreview();
  if (replay) replayReveal();
}
function setFont(fontVal, fontId, el) {
  cfg.font = fontVal;
  cfg.fontId = fontId || "";
  document.querySelectorAll("#fontOpts .opt, #customFontsList .cfont-chip").forEach(c => c.classList.remove("sel"));
  if (el) el.classList.add("sel");
  renderPreview();
}
function setSw(k, v, el) {
  cfg[k] = v;
  selInParent(el);
  renderPreview();
}
function setDur(mn, mx, el) { cfg.minS = mn; cfg.maxS = mx; selInParent(el); }
function setMaxC(c, el) { cfg.maxC = c; selInParent(el); }
function toggleBool(k, swId) {
  cfg[k] = !cfg[k];
  document.getElementById(swId).classList.toggle("on", cfg[k]);
  renderPreview();
}
function toggleSimView() {
  simForceSplit = !simForceSplit;
  document.getElementById("btnModeSplit").textContent = simForceSplit ? "👥 View: Split" : "👤 View: Single";
  renderPreview();
}
function replayReveal() {
  const box = document.getElementById("videoInner");
  box.classList.remove("rev-shutter", "rev-fade", "rev-slide", "rev-zoom_in", "rev-blur_in", "rev-iris");
  void box.offsetWidth;
  if (cfg.reveal && cfg.reveal !== "none") box.classList.add("rev-" + cfg.reveal);
}

function renderPreview() {
  const pbox = document.getElementById("previewBox");
  const inner = document.getElementById("videoInner");
  const stage = document.getElementById("stageContent");
  pbox.className = "preview-box ar-" + cfg.aspectRatio + " st-" + cfg.visualStyle;

  const radScale = cfg.corners ? Math.round(cfg.corners * 0.38) : 0;
  inner.style.borderRadius = radScale + "px";
  pbox.style.borderRadius = radScale + "px";
  inner.classList.remove("grade-moody", "grade-vintage", "grade-noir", "grade-warm", "grade-cool", "grade-vivid", "bdr-white", "bdr-gold", "bdr-neon");
  if (cfg.grade && cfg.grade !== "natural") inner.classList.add("grade-" + cfg.grade);
  if (cfg.border && cfg.border !== "none") inner.classList.add("bdr-" + cfg.border);

  const isSplitNow = (cfg.faceTracking === "fixed_split") || (cfg.faceTracking === "split" && simForceSplit);
  document.getElementById("btnModeSplit").classList.toggle("active", isSplitNow);

  if (isSplitNow && cfg.aspectRatio !== "16x9") {
    stage.className = "split-stack";
    stage.innerHTML = '<div class="split-pane cam-left">' + SVG_HOST + '</div><div class="split-pane cam-right">' + SVG_GUEST + '</div>';
  } else {
    stage.className = "cam-single";
    const shift = cfg.faceTracking === "single" && simSpeakerRight ? "-50%" : "0%";
    stage.innerHTML = '<div class="cam-pan" style="transform:translateX(' + shift + ')"><div class="cam-half cam-left">' + SVG_HOST + '</div><div class="cam-half cam-right">' + SVG_GUEST + '</div></div>';
  }

  stage.classList.remove("vfx-ken", "vfx-flash");
  const vfxEl = document.getElementById("vfxOverlay");
  vfxEl.className = "vfx-overlay";
  vfxEl.style.display = "none";
  if (cfg.vfx === "vignette") { vfxEl.className = "vfx-overlay vfx-vig"; vfxEl.style.display = "block"; }
  else if (cfg.vfx === "grain") { vfxEl.className = "vfx-overlay vfx-grain"; vfxEl.style.display = "block"; }
  else if (cfg.vfx === "cinema_fx") { vfxEl.className = "vfx-overlay vfx-vig vfx-grain"; vfxEl.style.display = "block"; }
  else if (cfg.vfx === "scanlines") { vfxEl.className = "vfx-overlay vfx-scan"; vfxEl.style.display = "block"; }
  else if (cfg.vfx === "ken_burns") { stage.classList.add("vfx-ken"); }
  else if (cfg.vfx === "beat_flash") { stage.classList.add("vfx-flash"); }

  document.getElementById("neonLine").style.display = (cfg.visualStyle === "neon_seam" && isSplitNow) ? "block" : "none";
  const pip = document.getElementById("pipOverlay");
  pip.style.display = cfg.visualStyle === "reaction_pip" ? "flex" : "none";
  pip.innerHTML = SVG_HOST;

  const wantHook = cfg.hookMode === "on" || cfg.hookMode === "custom" || (cfg.hookMode === "auto" && cfg.visualStyle === "hook_bar");
  const hk = document.getElementById("hookOverlay");
  hk.style.display = wantHook ? "block" : "none";
  if (cfg.hookMode === "custom" && cfg.hookText.trim()) {
    hk.textContent = cfg.hookText.trim().toUpperCase();
  } else {
    hk.innerHTML = 'THE REAL <span>STORY</span> INSIDE';
  }

  document.getElementById("glassBar").style.display = cfg.visualStyle === "glass_ui" ? "flex" : "none";
  document.getElementById("wmOverlay").textContent = cfg.wm ? cfg.wm : "";

  const capL = document.getElementById("capLayer");
  capL.style.display = cfg.captionLang === "off" || cfg.captionStyle === "off" ? "none" : "flex";
  capL.className = "cap-layer cap-pos-" + cfg.capPos + " cap-sz-" + cfg.capSize + " cs-" + cfg.captionStyle + (isSplitNow ? " is-split" : "");
  renderCaptionWords();
}

function renderCaptionWords() {
  const wrap = document.getElementById("capWords");
  const raw = cfg.captionLang === "hinglish" ? ["Aaj", "baat", "karenge"] : ["to", "get", "started"];
  const actIdx = capTick % raw.length;
  const isAllCaps = ["hormozi", "marker_lavender", "beasty", "popline"].includes(cfg.captionStyle);
  const fCss = loadedFontMap[cfg.font] ? ("'" + loadedFontMap[cfg.font] + "', sans-serif") : (FONT_CSS_MAP[cfg.font] || "");
  let st = "";
  if (fCss) st += "font-family:" + fCss + ";";
  if (cfg.fBold === "on") st += "font-weight:900;";
  else if (cfg.fBold === "off") st += "font-weight:400;";
  if (cfg.fItal === "on") st += "font-style:italic;";
  else if (cfg.fItal === "off") st += "font-style:normal;";
  if (cfg.fSp) st += "letter-spacing:" + (cfg.fSp * 0.45) + "px;";
  const outC = cfg.fOutCol || "#000000";
  const shPx = cfg.fShad > 0 ? cfg.fShad : (cfg.fShad === 0 ? 0 : 2);
  let ts = "";
  if (cfg.fOut === 0 && shPx === 0) ts = "none";
  else if (cfg.fOut > 0 || cfg.fOutCol || cfg.fShad >= 0) {
    const o = cfg.fOut > 0 ? Math.max(1, Math.round(cfg.fOut * 0.25)) : 1;
    ts = o + "px 0 0 " + outC + ",-" + o + "px 0 0 " + outC + ",0 " + o + "px 0 " + outC + ",0 -" + o + "px 0 " + outC + ",0 " + shPx + "px " + (shPx + 1) + "px rgba(0,0,0,.85)";
  }
  wrap.innerHTML = raw.map((w, i) => {
    let txt = w;
    if (cfg.capCase === "upper" || (cfg.capCase === "auto" && isAllCaps)) txt = w.toUpperCase();
    else if (cfg.capCase === "lower") txt = w.toLowerCase();
    const isAct = i === actIdx;
    const cls = isAct ? "cw act" : (i < actIdx ? "cw done" : "cw");
    let wSt = st;
    if (isAct && cfg.fHl) wSt += "color:" + cfg.fHl + ";";
    else if (!isAct && cfg.fCol) wSt += "color:" + cfg.fCol + ";";
    if (ts) wSt += "text-shadow:" + ts + ";";
    return '<span class="' + cls + '" style="' + wSt + '">' + txt + '</span>';
  }).join("");
}

setInterval(() => {
  capTick++;
  if (capTick % 6 === 0 && cfg.faceTracking === "single") {
    simSpeakerRight = !simSpeakerRight;
    renderPreview();
  } else {
    renderCaptionWords();
  }
}, 550);

async function apiPost(path, payload) {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ initData: tg?.initData || "", ...payload }),
  });
  return resp.json();
}

function renderVideos() {
  const q = document.getElementById("vidSearch").value.trim().toLowerCase();
  const list = document.getElementById("vidList");
  window._filteredVideos = videos.filter(v => v.name.toLowerCase().includes(q));
  if (!window._filteredVideos.length) {
    list.innerHTML = '<div style="font-size:12px;color:var(--muted);padding:8px">No matching videos in Drive Raw_Videos.</div>';
    return;
  }
  list.innerHTML = window._filteredVideos.map((v, idx) => {
    const sel = cfg.fileId === v.id ? "sel" : "";
    const mb = v.size ? Math.round(v.size / 1048576) + " MB" : "";
    const tx = v.transcriptId ? "📝 " : "";
    return '<div class="vid-item ' + sel + '" onclick="pickVideoIdx(' + idx + ')">' +
      '<div class="vid-name">' + tx + hEsc(v.name) + '</div><div class="vid-meta">' + mb + '</div></div>';
  }).join("");
}

function pickVideoIdx(idx) {
  const v = (window._filteredVideos || [])[idx];
  if (!v) return;
  cfg.fileId = v.id; cfg.fileName = v.name; cfg.transcriptId = v.transcriptId || "";
  document.getElementById("btnTest").disabled = false;
  document.getElementById("btnFull").disabled = false;
  const bar = document.getElementById("vidPickedBar");
  bar.style.display = "block";
  bar.textContent = "✓ Selected: " + v.name.slice(0, 34) + " — Tap Next below!";
  renderVideos();
  toast("Selected! Tap Next →");
}

function renderCustomFonts() {
  const box = document.getElementById("customFontsList");
  if (!customFonts.length) { box.innerHTML = ""; return; }
  box.innerHTML = customFonts.map((f, idx) => {
    const sel = cfg.font === f.file ? "sel" : "";
    const tag = f.storage === "github" ? "GH" : "GD";
    const fam = loadedFontMap[f.file] ? ("'" + loadedFontMap[f.file] + "',sans-serif") : "inherit";
    return '<div class="cfont-chip ' + sel + '" style="font-family:' + fam + '" onclick="pickCustomFontIdx(' + idx + ',this)">' +
      '<span>🔤 ' + hEsc(f.label) + ' <small style="opacity:.6">(' + tag + ')</small></span>' +
      '<span onclick="event.stopPropagation();delFontIdx(' + idx + ')">🗑️</span></div>';
  }).join("");
}

function pickCustomFontIdx(idx, el) {
  const f = customFonts[idx];
  if (!f) return;
  setFont(f.file, f.gdriveId || "", el);
}

async function delFontIdx(idx) {
  const f = customFonts[idx];
  if (!f) return;
  const res = await apiPost("/api/delete_font", { file: f.file });
  if (res.ok) {
    customFonts = res.fonts || [];
    if (cfg.font === f.file) setFont("auto", "", document.querySelector("#fontOpts .opt"));
    renderCustomFonts();
  }
}

async function uploadPhoneFont(inp) {
  const file = inp.files && inp.files[0];
  inp.value = "";
  if (!file) return;
  const low = file.name.toLowerCase();
  if (!low.endsWith(".ttf") && !low.endsWith(".otf")) {
    return toast("Pick a .ttf or .otf font file");
  }
  if (file.size > 4500000) return toast("Font must be under 4.5 MB");

  const btn = document.getElementById("btnUpFont");
  btn.disabled = true;
  btn.textContent = "⏳ Uploading " + file.name + "...";
  try {
    const buf = await file.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let bin = "";
    const chunk = 8192;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    const b64 = btoa(bin);
    const res = await apiPost("/api/upload_font", { filename: file.name, b64 });
    if (!res.ok) {
      toast(res.error || "Upload failed");
    } else {
      customFonts = res.fonts || [];
      const f = res.font;
      const famName = "PhoneFont_" + Date.now();
      try {
        const ff = new FontFace(famName, buf);
        await ff.load();
        document.fonts.add(ff);
        loadedFontMap[f.file] = famName;
      } catch (e) {}
      cfg.font = f.file;
      cfg.fontId = f.gdriveId || "";
      document.querySelectorAll("#fontOpts .opt").forEach(c => c.classList.remove("sel"));
      renderCustomFonts();
      renderPreview();
      toast("Font ready: " + f.label);
    }
  } catch (err) {
    toast("Font read failed");
  } finally {
    btn.disabled = false;
    btn.textContent = "📤 Upload Font From Phone (.ttf / .otf)";
  }
}

function renderPresets() {
  const box = document.getElementById("presetList");
  if (!presets.length) { box.innerHTML = '<div style="font-size:12px;color:var(--muted)">No saved presets yet.</div>'; return; }
  box.innerHTML = presets.map((p, idx) =>
    '<div class="vid-item" onclick="loadPresetIdx(' + idx + ')">' +
    '<div class="vid-name">⭐ ' + hEsc(p.name) + '</div>' +
    '<div class="vid-meta" onclick="event.stopPropagation();delPresetIdx(' + idx + ')">🗑️</div></div>'
  ).join("");
}

async function savePreset() {
  const nm = document.getElementById("presetName").value.trim();
  if (!nm) return toast("Enter preset name first");
  const { fileId, fileName, transcriptId, ...styleCfg } = cfg;
  const res = await apiPost("/api/presets", { action: "save", preset: { name: nm, cfg: styleCfg } });
  if (res.ok) { presets = res.presets; document.getElementById("presetName").value = ""; renderPresets(); toast("Preset Saved!"); }
  else toast(res.error || "Save failed");
}

function loadPresetIdx(idx) {
  const p = presets[idx];
  if (!p) return;
  Object.assign(cfg, p.cfg);
  syncAllSelectors();
  renderPreview();
  toast("Loaded: " + p.name);
}

async function delPresetIdx(idx) {
  const p = presets[idx];
  if (!p) return;
  const res = await apiPost("/api/presets", { action: "delete", name: p.name });
  if (res.ok) { presets = res.presets; renderPresets(); }
}

function syncAllSelectors() {
  const syncGroup = (id, attrVal) => {
    const parent = document.getElementById(id);
    if (!parent) return;
    [...parent.children].forEach(c => {
      const oc = c.getAttribute("onclick") || "";
      c.classList.toggle("sel", oc.includes("'" + attrVal + "'") || oc.includes("," + attrVal + ",") || oc.includes("(" + attrVal + ","));
    });
  };
  syncGroup("arOpts", cfg.aspectRatio);
  syncGroup("revOpts", cfg.reveal);
  syncGroup("vfxOpts", cfg.vfx || "none");
  syncGroup("crnOpts", cfg.corners);
  syncGroup("bdrOpts", cfg.border || "none");
  syncGroup("grdOpts", cfg.grade);
  syncGroup("ftOpts", cfg.faceTracking);
  syncGroup("stOpts", cfg.visualStyle);
  syncGroup("langOpts", cfg.captionLang);
  syncGroup("capOpts", cfg.captionStyle);
  syncGroup("cposOpts", cfg.capPos);
  syncGroup("cszOpts", cfg.capSize);
  syncGroup("ccaseOpts", cfg.capCase);
  syncGroup("fboldOpts", cfg.fBold || "auto");
  syncGroup("fitalOpts", cfg.fItal || "auto");
  syncGroup("foutOpts", cfg.fOut !== undefined ? cfg.fOut : -1);
  syncGroup("fshadOpts", cfg.fShad !== undefined ? cfg.fShad : -1);
  syncGroup("fspOpts", cfg.fSp || 0);
  syncGroup("fcolSw", cfg.fCol || "");
  syncGroup("fhlSw", cfg.fHl || "");
  syncGroup("foutColSw", cfg.fOutCol || "");
  syncGroup("hkOpts", cfg.hookMode);
  syncGroup("maxCOpts", cfg.maxC);
  syncGroup("logoOpts", cfg.logos || "smart_zoom");
  syncGroup("bgmModeOpts", cfg.bgmMode || "off");
  setBgmVol(cfg.bgmVol !== undefined ? cfg.bgmVol : 14);
  document.getElementById("bgmSettingsWrap").style.display = (cfg.bgmMode && cfg.bgmMode !== "off") ? "block" : "none";
  document.getElementById("swBgmDuck").classList.toggle("on", cfg.bgmDuck !== false);
  renderBgmList();
  document.querySelectorAll("#fontOpts .opt").forEach(c => {
    const oc = c.getAttribute("onclick") || "";
    c.classList.toggle("sel", oc.includes("'" + (cfg.font || "auto") + "'"));
  });
  renderCustomFonts();
  document.getElementById("wmInp").value = cfg.wm || "";
  document.getElementById("focusInp").value = cfg.focus || "";
  document.getElementById("hkTxt").value = cfg.hookText || "";
  document.getElementById("hkTxt").style.display = cfg.hookMode === "custom" ? "block" : "none";
  document.getElementById("swKx").classList.toggle("on", !!cfg.kineticExtras);
  document.getElementById("swNorm").classList.toggle("on", cfg.norm !== false);
  document.getElementById("swNoBlack").classList.toggle("on", cfg.noBlack !== false);
  document.getElementById("swTrimSil").classList.toggle("on", cfg.trimSil !== false);
  document.getElementById("swFillers").classList.toggle("on", cfg.fillers !== false);
  document.getElementById("swPunch").classList.toggle("on", cfg.punchPause !== false);
  document.getElementById("swPatInt").classList.toggle("on", cfg.patInt !== false);
}

async function launch(mode) {
  if (!cfg.fileId) return toast("Select a video first");
  document.getElementById("btnTest").disabled = true;
  document.getElementById("btnFull").disabled = true;
  const res = await apiPost("/api/launch", { cfg: { ...cfg, runMode: mode } });
  if (res.ok) {
    toast(mode === "test" ? "Quick Test Triggered!" : "Full Run Triggered!");
    if (tg) setTimeout(() => tg.close(), 700);
  } else {
    toast(res.error || "Launch failed");
    document.getElementById("btnTest").disabled = false;
    document.getElementById("btnFull").disabled = false;
  }
}

(async function init() {
  renderPreview();
  const res = await apiPost("/api/videos", {});
  if (res.ok) {
    videos = res.videos || [];
    presets = res.presets || [];
    customFonts = res.fonts || [];
    musicTracks = res.music || [];
    renderVideos();
    renderPresets();
    renderCustomFonts();
    renderBgmList();
  } else {
    document.getElementById("vidList").innerHTML = '<div style="font-size:12px;color:#f87171;padding:8px">' + hEsc(res.error || "Open from Telegram /start") + '</div>';
  }
})();

function setBgmMode(mode, el) {
  cfg.bgmMode = mode;
  selInParent(el);
  document.getElementById("bgmSettingsWrap").style.display = mode === "off" ? "none" : "block";
  document.getElementById("bgmHintTxt").textContent = mode === "rotate"
    ? "Rotates selected tracks cleanly across clips (different music per clip)."
    : "Same track plays consistently across EVERY clip of this podcast run.";
  if (mode === "off") stopBgmAudio();
  renderBgmList();
}

function setBgmVol(val) {
  const v = Math.max(2, Math.min(50, Number(val || 14)));
  cfg.bgmVol = v;
  const r = document.getElementById("bgmVolRange");
  if (r) r.value = v;
  document.getElementById("bgmVolLbl").textContent = v + "%";
  document.getElementById("knobTxt").textContent = v + "%";
  const circ = 144.5;
  const offset = circ - (v / 50.0) * circ;
  document.getElementById("knobArc").setAttribute("stroke-dashoffset", String(offset.toFixed(1)));
  const aud = document.getElementById("bgmAudioEl");
  if (aud) aud.volume = Math.min(1, v / 50.0);
}

function renderBgmList() {
  const box = document.getElementById("bgmList");
  if (!musicTracks.length) {
    box.innerHTML = '<div style="font-size:11.5px;color:var(--muted);padding:6px">No music found in Drive Background_Music folder. Upload below!</div>';
    return;
  }
  const picked = cfg.bgmIds || [];
  box.innerHTML = musicTracks.map((t, idx) => {
    const pos = picked.indexOf(t.id);
    const isSel = pos >= 0;
    const isPlaying = playingBgmId === t.id;
    const mb = t.size ? (t.size / 1048576).toFixed(1) + " MB" : "";
    const badge = isSel ? (cfg.bgmMode === "rotate" ? (" #" + (pos + 1)) : " ✓") : "";
    return '<div class="bgm-item ' + (isSel ? "sel" : "") + '" onclick="toggleBgmIdx(' + idx + ')">' +
      '<button class="play-btn ' + (isPlaying ? "playing" : "") + '" onclick="event.stopPropagation();togglePlayBgmIdx(' + idx + ')">' + (isPlaying ? "⏸" : "▶") + '</button>' +
      '<div style="flex:1;min-width:0"><div class="vid-name">' + hEsc(t.name) + '<span style="color:var(--accent2)">' + badge + '</span></div>' +
      '<div class="vid-meta">' + mb + '</div></div>' +
      '<span onclick="event.stopPropagation();delBgmIdx(' + idx + ')" style="padding:4px">🗑️</span></div>';
  }).join("");
}

function toggleBgmIdx(idx) {
  const t = musicTracks[idx];
  if (!t) return;
  if (cfg.bgmMode === "rotate") {
    const cur = cfg.bgmIds || [];
    const pos = cur.indexOf(t.id);
    cfg.bgmIds = pos >= 0 ? cur.filter(id => id !== t.id) : [...cur, t.id];
  } else {
    cfg.bgmIds = (cfg.bgmIds && cfg.bgmIds[0] === t.id) ? [] : [t.id];
  }
  renderBgmList();
}

function togglePlayBgmIdx(idx) {
  const t = musicTracks[idx];
  if (!t) return;
  const aud = document.getElementById("bgmAudioEl");
  if (playingBgmId === t.id && !aud.paused) {
    stopBgmAudio();
    return;
  }
  playingBgmId = t.id;
  aud.src = "/api/bgm_audio?id=" + encodeURIComponent(t.id) + "&initData=" + encodeURIComponent(tg?.initData || "");
  aud.volume = Math.min(1, (cfg.bgmVol || 14) / 50.0);
  aud.onended = () => stopBgmAudio();
  aud.onerror = () => { toast("Audio stream error"); stopBgmAudio(); };
  aud.play().then(() => {
    document.getElementById("bgmNowPlaying").style.display = "flex";
    document.getElementById("bgmNowTxt").textContent = "🔊 " + t.name.slice(0, 26);
    renderBgmList();
  }).catch(() => {
    toast("Tap again to allow audio playback");
    stopBgmAudio();
  });
}

function stopBgmAudio() {
  const aud = document.getElementById("bgmAudioEl");
  if (aud) { aud.pause(); aud.removeAttribute("src"); }
  playingBgmId = "";
  const np = document.getElementById("bgmNowPlaying");
  if (np) np.style.display = "none";
  renderBgmList();
}

async function refreshBgmList() {
  const res = await apiPost("/api/music", {});
  if (res.ok) {
    musicTracks = res.music || [];
    renderBgmList();
    toast("Found " + musicTracks.length + " track(s) in Drive");
  } else toast(res.error || "Refresh failed");
}

async function delBgmIdx(idx) {
  const t = musicTracks[idx];
  if (!t) return;
  if (playingBgmId === t.id) stopBgmAudio();
  const res = await apiPost("/api/delete_bgm", { fileId: t.id });
  if (res.ok) {
    musicTracks = res.music || [];
    cfg.bgmIds = (cfg.bgmIds || []).filter(id => id !== t.id);
    renderBgmList();
    toast("Removed from Drive");
  }
}

async function uploadPhoneBgm(inp) {
  const file = inp.files && inp.files[0];
  inp.value = "";
  if (!file) return;
  if (file.size > 25000000) return toast("Audio must be under 25 MB");
  const btn = document.getElementById("btnUpBgm");
  btn.disabled = true;
  btn.textContent = "⏳ Saving to Drive: " + file.name + "...";
  try {
    const fd = new FormData();
    fd.append("initData", tg?.initData || "");
    fd.append("file", file);
    const resp = await fetch("/api/upload_bgm", { method: "POST", body: fd });
    const res = await resp.json();
    if (!res.ok) {
      toast(res.error || "Upload failed");
    } else {
      musicTracks = res.music || [];
      if (res.track?.id) {
        if (cfg.bgmMode === "rotate") cfg.bgmIds = [...(cfg.bgmIds || []), res.track.id];
        else cfg.bgmIds = [res.track.id];
      }
      renderBgmList();
      toast("Saved to Drive: " + (res.track?.name || file.name));
    }
  } catch (err) {
    toast("Upload failed");
  } finally {
    btn.disabled = false;
    btn.textContent = "📤 Upload Music From Phone (Saves to Drive)";
  }
}
</script>
</body>
</html>`;
