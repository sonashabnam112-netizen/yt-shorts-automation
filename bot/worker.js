/**
 * Cloudflare Worker: 24/7 Telegram Webhook + GDrive Video Browser + GitHub Actions Trigger
 *
 * Required Secrets / Vars:
 * - TELEGRAM_BOT_TOKEN
 * - ALLOWED_TELEGRAM_USER_ID
 * - GDRIVE_CLIENT_ID
 * - GDRIVE_CLIENT_SECRET
 * - GDRIVE_REFRESH_TOKEN
 * - RAW_FOLDER_ID
 * - GH_PAT (Fine-grained PAT with Actions: Read & Write)
 * - GH_REPO (e.g. "username/yt-shorts-automation")
 * - GH_BRANCH (optional, defaults to "main")
 * Required KV binding:
 * - BOT_STATE
 */

const PAGE_SIZE = 6;
const VIDEO_EXTS = [".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"];
const TRANSCRIPT_EXTS = [".json", ".vtt", ".srt", ".txt"];

const AR_CODE_MAP = {
  "0": "9x16",
  "1": "4x5",
  "2": "1x1",
  "3": "16x9",
};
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

const LABEL_AR = {
  "9x16": "9:16 Vertical",
  "4x5": "4:5 Portrait",
  "1x1": "1:1 Square",
  "16x9": "16:9 Landscape",
};
const LABEL_FT = {
  single: "Single Speaker",
  split: "2-Person Smart Split",
  fixed_split: "50/50 Fixed Split (No Track)",
  off: "Off",
};
const LABEL_ST = {
  crop: "Full Screen Crop",
  blur: "Blur Background",
  cards: "Warm Editorial Cards",
  glass: "Glass Clean",
  glass_ui: "Glass + Player Bar",
  collage: "Paper Collage",
  retro_os: "Retro OS Grid",
  debate_glow: "Debate Glow",
  tilted_bento: "Tilted Bento",
  reaction_pip: "Reaction PiP",
  neon_seam: "Neon Seam Pill",
  matte_square: "Matte Square",
  cinema_shutter: "Cinema Shutter",
  white_cutout: "White Cutout Card",
  hook_bar: "Dark Hook Bar",
};
const LABEL_CAP_STYLE = {
  hormozi: "Hormozi Bold",
  neon_green: "Neon Green Glow",
  gold_tier: "Gold 2-Tier Glow",
  red_script: "Red Script Kinetic",
  gold_italic: "Gold + Italic Kinetic",
  red_callout: "Red Callout + Micro",
  burgundy_box: "Burgundy Box",
  clean_doc: "Clean Doc Fade",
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
  typewriter: "Typewriter Cursor",
  font_shuffle: "Font Shuffle",
  highlighter_box: "Highlighter Neon",
  deep_diver: "Deep Diver Bar",
  breathe: "Breathe Neon",
  backdrop: "Cinema Backdrop",
  stack_cut: "Stack Cut",
  pod_magenta: "Pod Magenta",
  crossline: "Crossline Stagger",
  off: "No Captions",
};
const CAP_PAGES = [
  [
    [{ text: "🔥 Hormozi Bold", callback_data: "cap:hormozi" }, { text: "✨ Neon Green", callback_data: "cap:neon_green" }],
    [{ text: "🥇 Gold 2-Tier", callback_data: "cap:gold_tier" }, { text: "🎭 Red Script", callback_data: "cap:red_script" }],
    [{ text: "🎨 Gold Italic", callback_data: "cap:gold_italic" }, { text: "🎯 Red Callout", callback_data: "cap:red_callout" }],
    [{ text: "🟥 Burgundy Box", callback_data: "cap:burgundy_box" }, { text: "🕊️ Clean Doc", callback_data: "cap:clean_doc" }],
  ],
  [
    [{ text: "💜 Lavender Marker", callback_data: "cap:marker_lavender" }, { text: "🔴 Red Glide Pill", callback_data: "cap:glide_red" }],
    [{ text: "🟡 Chip Highlight", callback_data: "cap:chip_yellow" }, { text: "🏷️ Tilted Stickers", callback_data: "cap:sticker" }],
    [{ text: "💬 Comic Bubble", callback_data: "cap:comic_bubble" }, { text: "🟠 Bouncing Dot", callback_data: "cap:bouncing_dot" }],
    [{ text: "✨ Doodle Spark", callback_data: "cap:doodle_spark" }, { text: "✍️ Handwritten Wave", callback_data: "cap:handwritten_wave" }],
  ],
  [
    [{ text: "🔐 Decode Matrix", callback_data: "cap:decode" }, { text: "🩷 Baby Steps Pink", callback_data: "cap:baby_steps" }],
    [{ text: "🩵 Youshaei Mint", callback_data: "cap:youshaei" }, { text: "🎆 Glitch 3D", callback_data: "cap:glitch_3d" }],
    [{ text: "🕹️ Retro 3D", callback_data: "cap:retro_3d" }, { text: "🦁 Beasty Glow", callback_data: "cap:beasty" }],
    [{ text: "🟣 Popline Bar", callback_data: "cap:popline" }, { text: "👾 Typewriter", callback_data: "cap:typewriter" }],
  ],
  [
    [{ text: "🔀 Font Shuffle", callback_data: "cap:font_shuffle" }, { text: "🟦 Highlighter Neon", callback_data: "cap:highlighter_box" }],
    [{ text: "📏 Deep Diver Bar", callback_data: "cap:deep_diver" }, { text: "💚 Breathe Neon", callback_data: "cap:breathe" }],
    [{ text: "🎞️ Cinema Backdrop", callback_data: "cap:backdrop" }, { text: "🧱 Stack Cut", callback_data: "cap:stack_cut" }],
    [{ text: "💖 Pod Magenta", callback_data: "cap:pod_magenta" }, { text: "📐 Crossline", callback_data: "cap:crossline" }],
  ],
];
const LABEL_LANG = {
  english: "🇬🇧 English",
  hinglish: "🇮🇳 Hinglish",
  off: "🚫 Off",
};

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
    if (request.method === "GET") {
      return new Response("yt-shorts-telegram-bot is running.", { status: 200 });
    }
    if (request.method !== "POST") {
      return new Response("Method Not Allowed", { status: 405 });
    }

    try {
      const update = await request.json();
      await handleUpdate(update, env);
    } catch (err) {
      console.error("Webhook error:", err);
    }
    // Always return 200 OK quickly so Telegram never enters retry storms
    return new Response("OK", { status: 200 });
  },
};

async function handleUpdate(update, env) {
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
    if (text.startsWith("/start") || text.startsWith("/videos") || text.startsWith("/list")) {
      await showVideoList(env, chatId, userId, 0, null);
    } else {
      await tgCall(env, "sendMessage", {
        chat_id: chatId,
        text: "Send /start to browse videos in your Google Drive Raw_Videos folder.",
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
      if (!item) {
        await showVideoList(env, chatId, userId, 0, messageId);
        return;
      }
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
        text: "❌ Cancelled. Send /start anytime to pick a video.",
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
    if (editMessageId) {
      await tgCall(env, "editMessageText", {
        chat_id: chatId,
        message_id: editMessageId,
        text: emptyText,
        parse_mode: "HTML",
        reply_markup: markup,
      });
    } else {
      await tgCall(env, "sendMessage", {
        chat_id: chatId,
        text: emptyText,
        parse_mode: "HTML",
        reply_markup: markup,
      });
    }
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
    return [
      {
        text: `🎬 ${badge}${shortName} (${formatBytes(v.size)})`,
        callback_data: `sel:${globalIdx}`,
      },
    ];
  });

  const navRow = [];
  if (safePage > 0) navRow.push({ text: "⬅️ Prev", callback_data: `pg:${safePage - 1}` });
  navRow.push({ text: "🔄 Refresh", callback_data: "act:refresh" });
  if (safePage + 1 < totalPages) navRow.push({ text: "Next ➡️", callback_data: `pg:${safePage + 1}` });
  keyboard.push(navRow);

  const text =
    `📂 <b>Select a video to process</b> (Page ${safePage + 1}/${totalPages})\n` +
    `<i>📝 = matching transcript detected in Drive</i>`;

  if (editMessageId) {
    await tgCall(env, "editMessageText", {
      chat_id: chatId,
      message_id: editMessageId,
      text,
      parse_mode: "HTML",
      reply_markup: { inline_keyboard: keyboard },
    });
  } else {
    await tgCall(env, "sendMessage", {
      chat_id: chatId,
      text,
      parse_mode: "HTML",
      reply_markup: { inline_keyboard: keyboard },
    });
  }
}

async function askAspectRatio(env, chatId, messageId, session) {
  const txNote = session.transcriptName ? `\n📝 Transcript: <code>${escHtml(session.transcriptName)}</code>` : "";
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text: `🎬 <b>${escHtml(session.fileName)}</b>${txNote}\n\n<b>Step 1/6: Choose Aspect Ratio</b>`,
    reply_markup: {
      inline_keyboard: [
        [
          { text: "📱 9:16 Vertical", callback_data: "ar:9x16" },
          { text: "📐 4:5 Portrait", callback_data: "ar:4x5" },
        ],
        [
          { text: "⬛ 1:1 Square", callback_data: "ar:1x1" },
          { text: "🖥️ 16:9 Landscape", callback_data: "ar:16x9" },
        ],
        [{ text: "⬅️ Back to Videos", callback_data: "act:refresh" }],
      ],
    },
  });
}

async function askFaceTracking(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text:
      `🎬 <b>${escHtml(session.fileName)}</b>\n` +
      `📐 Aspect: <b>${LABEL_AR[session.aspectRatio]}</b>\n\n` +
      `<b>Step 2/6: Face Tracking Mode</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "👤 Single Active Speaker", callback_data: "ft:single" }],
        [{ text: "👥 2-Person Smart Split", callback_data: "ft:split" }],
        [{ text: "✂️ 50/50 Fixed Split (No Track)", callback_data: "ft:fixed_split" }],
        [{ text: "🚫 Off (Center Crop / Static)", callback_data: "ft:off" }],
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
    text:
      `🎬 <b>${escHtml(session.fileName)}</b>\n` +
      `📐 Aspect: <b>${LABEL_AR[session.aspectRatio]}</b>\n` +
      `👤 Face Track: <b>${LABEL_FT[session.faceTracking]}</b>\n\n` +
      `<b>Step 3/6: Choose Style / Effect</b>`,
    reply_markup: {
      inline_keyboard: [
        [
          { text: "🎬 Full Crop", callback_data: "st:crop" },
          { text: "🌫️ Blur BG", callback_data: "st:blur" },
        ],
        [
          { text: "🃏 Warm Cards", callback_data: "st:cards" },
          { text: "🪩 Glass Clean", callback_data: "st:glass" },
        ],
        [
          { text: "🎛️ Glass + Bar", callback_data: "st:glass_ui" },
          { text: "📰 Paper Collage", callback_data: "st:collage" },
        ],
        [
          { text: "🖥️ Retro OS Grid", callback_data: "st:retro_os" },
          { text: "⚔️ Debate Glow", callback_data: "st:debate_glow" },
        ],
        [
          { text: "📐 Tilted Bento", callback_data: "st:tilted_bento" },
          { text: "🖼️ Reaction PiP", callback_data: "st:reaction_pip" },
        ],
        [
          { text: "🟣 Neon Seam", callback_data: "st:neon_seam" },
          { text: "🎞️ Matte Square", callback_data: "st:matte_square" },
        ],
        [
          { text: "🎥 Cinema Shutter", callback_data: "st:cinema_shutter" },
          { text: "⬜ White Cutout", callback_data: "st:white_cutout" },
        ],
        [{ text: "⚡ Dark Hook Bar", callback_data: "st:hook_bar" }],
        [{ text: "⬅️ Back", callback_data: "act:back_ft" }],
      ],
    },
  });
}

async function askCaptions(env, chatId, messageId, session, pageIdx = 0) {
  const safePg = Math.max(0, Math.min(pageIdx, CAP_PAGES.length - 1));
  const curLang = session.captionLang === "hinglish" ? "🇮🇳 Hinglish (Tap to switch 🇬🇧 EN)" : "🇬🇧 English (Tap to switch 🇮🇳 HI)";
  const navRow = [];
  if (safePg > 0) navRow.push({ text: "⬅️ Prev Styles", callback_data: `cpg:${safePg - 1}` });
  navRow.push({ text: `📄 Page ${safePg + 1}/${CAP_PAGES.length}`, callback_data: "act:noop_cap" });
  if (safePg + 1 < CAP_PAGES.length) navRow.push({ text: "More Styles ➡️", callback_data: `cpg:${safePg + 1}` });

  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text:
      `🎬 <b>${escHtml(session.fileName)}</b>\n` +
      `📐 Aspect: <b>${LABEL_AR[session.aspectRatio]}</b>\n` +
      `👤 Face Track: <b>${LABEL_FT[session.faceTracking]}</b>\n` +
      `🎨 Style: <b>${LABEL_ST[session.visualStyle]}</b>\n\n` +
      `<b>Step 4/6: Caption & Kinetic Typography (Page ${safePg + 1}/${CAP_PAGES.length})</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: `🌐 Lang: ${curLang}`, callback_data: "act:flip_lang" }],
        ...CAP_PAGES[safePg],
        navRow,
        [
          { text: "🚫 No Captions", callback_data: "cap:off" },
          { text: "⬅️ Back", callback_data: "act:back_st" },
        ],
      ],
    },
  });
}

async function askKineticExtras(env, chatId, messageId, session) {
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text:
      `🎬 <b>${escHtml(session.fileName)}</b>\n` +
      `📐 ${LABEL_AR[session.aspectRatio]} | 👤 ${LABEL_FT[session.faceTracking]}\n` +
      `🎨 ${LABEL_ST[session.visualStyle]} | 💬 ${formatCaptionLabel(session)}\n\n` +
      `<b>Step 5/6: Depth Intro & Quote Outro?</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "🎭 Depth Text-Behind-Speaker + Quote Outro ON", callback_data: "kx:on" }],
        [{ text: "⚡ Standard Clean (Extras OFF)", callback_data: "kx:off" }],
        [{ text: "⬅️ Back", callback_data: "act:back_cap" }],
      ],
    },
  });
}

async function askLaunchMode(env, chatId, messageId, session) {
  const txLine = session.transcriptName
    ? `📝 Transcript: <code>${escHtml(session.transcriptName)}</code>`
    : `🎙️ Transcript: Auto via Groq Whisper`;
  const kxLabel = session.kineticExtras === "off" ? "Standard Clean" : "Depth Intro + Quote Outro ON";

  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    text:
      `🎬 <b>${escHtml(session.fileName)}</b>\n` +
      `${txLine}\n` +
      `📐 Aspect: <b>${LABEL_AR[session.aspectRatio]}</b>\n` +
      `👤 Track: <b>${LABEL_FT[session.faceTracking]}</b>\n` +
      `🎨 Style: <b>${LABEL_ST[session.visualStyle]}</b>\n` +
      `💬 Captions: <b>${formatCaptionLabel(session)}</b>\n` +
      `🎭 Extras: <b>${kxLabel}</b>\n\n` +
      `<b>Step 6/6: Choose Run Mode</b>`,
    reply_markup: {
      inline_keyboard: [
        [{ text: "🚀 Start Full Run (All Shorts + Move to Processed)", callback_data: "act:go_full" }],
        [{ text: "⚡ Quick Test Run (1 Short Only, Keep in Raw)", callback_data: "act:go_test" }],
        [
          { text: "⬅️ Change Settings", callback_data: "act:back_ar" },
          { text: "❌ Cancel", callback_data: "act:cancel" },
        ],
      ],
    },
  });
}

async function launchWorkflow(env, chatId, messageId, session, runMode = "full") {
  const branch = env.GH_BRANCH || "main";
  const url = `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/process_video.yml/dispatches`;
  const capMode = encodeCaptionMode(session);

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
        caption_mode: capMode,
        kinetic_extras: session.kineticExtras || "on",
        run_mode: runMode,
        chat_id: String(chatId),
      },
    }),
  });

  if (!ghResp.ok) {
    const errText = await ghResp.text();
    await tgCall(env, "editMessageText", {
      chat_id: chatId,
      message_id: messageId,
      parse_mode: "HTML",
      text: `❌ Failed to trigger GitHub Actions (${ghResp.status}):\n<pre>${escHtml(errText.slice(0, 600))}</pre>`,
    });
    return;
  }

  const runBadge = runMode === "test" ? "⚡ <b>Quick Test Run Triggered!</b> (1 Short only, Drive untouched)" : "🚀 <b>Full Workflow Triggered!</b>";
  await tgCall(env, "editMessageText", {
    chat_id: chatId,
    message_id: messageId,
    parse_mode: "HTML",
    disable_web_page_preview: true,
    text:
      `${runBadge}\n` +
      `🎬 Video: <code>${escHtml(session.fileName)}</code>\n` +
      `📐 ${LABEL_AR[session.aspectRatio]} | 👤 ${LABEL_FT[session.faceTracking]} | 🎨 ${LABEL_ST[session.visualStyle]} | 💬 ${formatCaptionLabel(session)}\n\n` +
      `🔗 <a href="https://github.com/${env.GH_REPO}/actions">Track Live Progress on GitHub Actions</a>\n` +
      `You'll receive finished output right here when done.`,
  });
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
  if (!resp.ok) {
    throw new Error(`Google OAuth refresh failed: ${await resp.text()}`);
  }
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
  if (!resp.ok) {
    throw new Error(`Drive list failed: ${await resp.text()}`);
  }
  const { files = [] } = await resp.json();

  const transcriptsByStem = {};
  for (const f of files) {
    const ext = getExt(f.name);
    if (TRANSCRIPT_EXTS.includes(ext)) {
      const stem = getStem(f.name);
      // Prefer richer formats if multiple exist
      if (!transcriptsByStem[stem] || TRANSCRIPT_EXTS.indexOf(ext) < TRANSCRIPT_EXTS.indexOf(getExt(transcriptsByStem[stem].name))) {
        transcriptsByStem[stem] = f;
      }
    }
  }

  const videos = [];
  for (const f of files) {
    const isVideo =
      (f.mimeType && f.mimeType.startsWith("video/")) || VIDEO_EXTS.includes(getExt(f.name));
    if (!isVideo) continue;
    const tx = transcriptsByStem[getStem(f.name)];
    videos.push({
      id: f.id,
      name: f.name,
      size: Number(f.size || 0),
      transcriptId: tx ? tx.id : "",
      transcriptName: tx ? tx.name : "",
    });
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
  if (mb >= 1024) return `${(mb / 1024).toFixed(1)} GB`;
  return `${Math.round(mb)} MB`;
}

function escHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
