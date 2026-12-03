/* ══════════════════════════════════════════
   VideoAI Mini App — JavaScript
   Telegram WebApp SDK integration
══════════════════════════════════════════ */

const tg       = window.Telegram.WebApp;
const initData = tg.initData || "";
const user     = tg.initDataUnsafe?.user || {};

// ── State ─────────────────────────────────
let state = {
  userId:         user.id       || null,
  username:       user.username || null,
  fullName:       (user.first_name || "") + (user.last_name ? " " + user.last_name : ""),
  status:         "loading",   // loading | free | paid | pending | payment_required
  selectedSlot:   null,        // 1 | 2 | 3
  selectedPrompt: null,        // full prompt text of selected card
  presets:        [],          // array of {slot, prompt_label, prompt_text, video_url}
  selectedMethod: null,
  screenshotFile: null,
  orderId:        null,
  accountToCopy:  "",
  paymentInfo:    {},
};

// ── Init ──────────────────────────────────
tg.ready();
tg.expand();
tg.setHeaderColor("bg_color");

window.addEventListener("DOMContentLoaded", async () => {
  await Promise.all([loadPresets(), loadUserStatus(), loadPaymentInfo()]);
});

// ══════════════════════════════════════════
// TOAST
// ══════════════════════════════════════════
function showToast(msg, duration = 2500) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), duration);
}

// ══════════════════════════════════════════
// SCREEN SWITCHER
// ══════════════════════════════════════════
function showScreen(id) {
  document.querySelectorAll(".screen").forEach(s => s.classList.remove("active"));
  document.getElementById(id).classList.add("active");
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ══════════════════════════════════════════
// LOAD USER STATUS
// ══════════════════════════════════════════
async function loadUserStatus() {
  if (!state.userId) {
    setStatus("free");
    return;
  }
  try {
    const res  = await fetch(`/api/status?user_id=${state.userId}`);
    const data = await res.json();
    setStatus(data.status);
  } catch {
    setStatus("free");
  }
}

function setStatus(s) {
  state.status = s;

  const banner = document.getElementById("status-banner");
  const configs = {
    free:             { show: true,  cls: "banner-free",    text: "✨ 1 ነፃ ሙከራ አለዎት — ፕሮምፕት ምረጡ!" },
    paid:             { show: true,  cls: "banner-paid",    text: "✅ ምዝገባ ንቁ ነው — ሙሉ ተደራሽነት አለዎት" },
    pending:          { show: true,  cls: "banner-pending", text: "⏳ ክፍያ በማረጋገጥ ላይ ነው..." },
    payment_required: { show: true,  cls: "banner-warn",    text: "💳 ምዝገባ ያስፈልጋል — ነፃ ሙከራ ጥቅም ላይ ውሏል" },
    loading:          { show: false, cls: "",               text: "" },
  };

  const cfg = configs[s] || configs.loading;
  banner.className = `status-banner ${cfg.cls}`;
  banner.textContent = cfg.text;
  banner.style.display = cfg.show ? "flex" : "none";

  refreshGenerateButton();
}

// ══════════════════════════════════════════
// LOAD PRESETS
// ══════════════════════════════════════════
async function loadPresets() {
  try {
    const res  = await fetch("/api/prompts");
    const data = await res.json();
    state.presets = data.prompts || [];
  } catch {
    state.presets = [];
  }
  renderPromptCards();
}

function renderPromptCards() {
  const loading = document.getElementById("prompts-loading");
  const container = document.getElementById("prompt-cards");

  loading.style.display = "none";
  container.style.display = "flex";
  container.innerHTML = "";

  if (!state.presets.length) {
    container.innerHTML = '<p style="color:var(--hint);text-align:center;padding:20px;">ፕሮምፕቶች አልተገኙም።</p>';
    return;
  }

  // Emoji decorations per slot
  const decorations = ["🌅", "🏙️", "🌊"];

  state.presets.forEach((preset, i) => {
    const card = document.createElement("div");
    card.className = "prompt-card";
    card.dataset.slot = preset.slot;
    card.setAttribute("role", "button");
    card.setAttribute("tabindex", "0");

    card.innerHTML = `
      <div class="prompt-card-inner">
        <div class="prompt-emoji">${decorations[i] || "🎬"}</div>
        <div class="prompt-card-body">
          <div class="prompt-title">${escHtml(preset.prompt_label)}</div>
          <div class="prompt-desc">${escHtml(preset.prompt_text)}</div>
        </div>
        <div class="prompt-check" id="check-${preset.slot}">✓</div>
      </div>
      ${preset.video_url ? `<div class="has-preview-badge">🎬 ቅድሚያ ቪዲዮ ይመልከቱ</div>` : ""}
    `;

    card.addEventListener("click",   () => selectCard(preset.slot));
    card.addEventListener("keydown",  e => { if (e.key === "Enter" || e.key === " ") selectCard(preset.slot); });

    container.appendChild(card);
  });
}

function selectCard(slot) {
  state.selectedSlot = slot;
  const preset = state.presets.find(p => p.slot === slot);
  if (!preset) return;

  state.selectedPrompt = preset.prompt_text;

  // Update card highlight
  document.querySelectorAll(".prompt-card").forEach(c => c.classList.remove("selected"));
  const card = document.querySelector(`.prompt-card[data-slot="${slot}"]`);
  if (card) {
    card.classList.add("selected");
    card.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // Show selected preview
  const preview = document.getElementById("selected-preview");
  document.getElementById("selected-text").textContent = preset.prompt_text;
  preview.style.display = "block";

  // Haptic feedback
  if (tg.HapticFeedback) tg.HapticFeedback.selectionChanged();

  refreshGenerateButton();
}

function refreshGenerateButton() {
  const btn     = document.getElementById("generate-btn");
  const btnIcon = document.getElementById("btn-icon");
  const btnText = document.getElementById("btn-text");

  if (state.status === "pending") {
    btn.disabled      = true;
    btnIcon.textContent = "⏳";
    btnText.textContent = "ክፍያ በማረጋገጥ ላይ...";
    return;
  }

  if (!state.selectedSlot) {
    btn.disabled      = true;
    btnIcon.textContent = "🎬";
    btnText.textContent = "ፕሮምፕት ምረጥ";
    return;
  }

  if (state.status === "free") {
    btn.disabled      = false;
    btnIcon.textContent = "✨";
    btnText.textContent = "ነፃ ሙከራ — ቪዲዮ ፍጠር";
    return;
  }

  if (state.status === "paid") {
    btn.disabled      = false;
    btnIcon.textContent = "🎬";
    btnText.textContent = "ቪዲዮ ፍጠር";
    return;
  }

  // payment_required or unknown
  btn.disabled      = false;
  btnIcon.textContent = "💳";
  btnText.textContent = "ምዝገባ ያስፈልጋል";
}

// ══════════════════════════════════════════
// GENERATE BUTTON
// ══════════════════════════════════════════
document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("generate-btn").addEventListener("click", handleGenerate);
});

async function handleGenerate() {
  if (!state.selectedSlot || !state.selectedPrompt) return;

  if (state.status === "pending") return;

  if (state.status === "payment_required") {
    showScreen("screen-payment");
    return;
  }

  const isFree = state.status === "free";
  await runGenerate(state.selectedPrompt, state.selectedSlot, isFree);
}

async function runGenerate(prompt, slot, isFree) {
  const btn     = document.getElementById("generate-btn");
  const btnIcon = document.getElementById("btn-icon");
  const btnText = document.getElementById("btn-text");
  const spinner = document.getElementById("btn-spinner");

  btn.disabled          = true;
  btnIcon.style.display = "none";
  btnText.style.display = "none";
  spinner.style.display = "inline-block";

  try {
    const res = await fetch("/api/generate", {
      method:  "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_id:   state.userId,
        username:  state.username,
        full_name: state.fullName,
        prompt:    prompt,
        slot:      slot,
        is_free:   isFree,
        init_data: initData,
      }),
    });

    const data = await res.json();

    if (data.status === "ok") {
      await loadUserStatus();  // Refresh status after generation
      showResult(data.message || "ቪዲዮ ትዕዛዝ ደርሷል!", data.video_url || "");

    } else if (data.status === "payment_required") {
      showScreen("screen-payment");

    } else {
      showToast("❌ ስህተት ተፈጥሯል። እንደገና ይሞክሩ።");
    }

  } catch {
    showToast("❌ ኔትወርክ ስህተት። እንደገና ይሞክሩ።");
  } finally {
    btnIcon.style.display = "inline";
    btnText.style.display = "inline";
    spinner.style.display = "none";
    refreshGenerateButton();
  }
}

function showResult(message, videoUrl) {
  const area    = document.getElementById("result-area");
  const content = document.getElementById("result-content");

  content.innerHTML = "";

  // Message paragraph
  const msgEl = document.createElement("p");
  msgEl.className = "result-message";
  msgEl.textContent = message;
  content.appendChild(msgEl);

  // Video preview if URL is available
  if (videoUrl) {
    const videoWrap = document.createElement("div");
    videoWrap.className = "video-preview-wrap";

    // Try embedding as <video> first; fall back to link
    const isDirectVideo = /\.(mp4|webm|mov|ogg)(\?|$)/i.test(videoUrl);
    if (isDirectVideo) {
      const video = document.createElement("video");
      video.src         = videoUrl;
      video.controls    = true;
      video.autoplay    = false;
      video.className   = "video-player";
      video.playsInline = true;
      videoWrap.appendChild(video);
    } else {
      const link = document.createElement("a");
      link.href      = videoUrl;
      link.target    = "_blank";
      link.rel       = "noopener noreferrer";
      link.className = "video-link-btn";
      link.textContent = "▶️ ቪዲዮ ለመመልከት ጫን";
      videoWrap.appendChild(link);
    }

    content.appendChild(videoWrap);
  }

  area.style.display = "block";
  area.scrollIntoView({ behavior: "smooth" });
}

function resetGenerator() {
  document.getElementById("result-area").style.display    = "none";
  document.getElementById("selected-preview").style.display = "none";

  // Deselect all cards
  document.querySelectorAll(".prompt-card").forEach(c => c.classList.remove("selected"));
  state.selectedSlot   = null;
  state.selectedPrompt = null;

  refreshGenerateButton();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

// ══════════════════════════════════════════
// PAYMENT INFO
// ══════════════════════════════════════════
async function loadPaymentInfo() {
  try {
    const res  = await fetch("/api/payment-info");
    state.paymentInfo = await res.json();
    const price = state.paymentInfo.price || 490;
    document.getElementById("price-display").textContent = `${price} ብር`;
  } catch {
    // ignore
  }
}

function selectMethod(method) {
  state.selectedMethod = method;

  document.querySelectorAll(".method-card").forEach(c => c.classList.remove("selected"));
  document.getElementById(`method-${method.toLowerCase()}`).classList.add("selected");

  const pi = state.paymentInfo;
  if (method === "CBE") {
    document.getElementById("detail-label").textContent   = "የባንክ ቁጥር";
    document.getElementById("detail-account").textContent = pi.cbe_account  || "—";
    state.accountToCopy = pi.cbe_account || "";
  } else {
    document.getElementById("detail-label").textContent   = "ስልክ ቁጥር";
    document.getElementById("detail-account").textContent = pi.telebirr_account || "—";
    state.accountToCopy = pi.telebirr_account || "";
  }

  document.getElementById("detail-name").textContent   = pi.account_name || "—";
  document.getElementById("detail-amount").textContent = `${pi.price || 490} ብር`;

  document.getElementById("payment-details").style.display = "block";
  document.getElementById("upload-section").style.display  = "block";

  if (tg.HapticFeedback) tg.HapticFeedback.selectionChanged();
}

function copyAccount() {
  if (!state.accountToCopy) return;
  navigator.clipboard.writeText(state.accountToCopy)
    .then(() => showToast("✅ ተቀድቷል!"))
    .catch(() => showToast(state.accountToCopy));
}

// ══════════════════════════════════════════
// SCREENSHOT + SUBMIT
// ══════════════════════════════════════════
function previewScreenshot(event) {
  const file = event.target.files[0];
  if (!file) return;

  state.screenshotFile = file;

  const preview = document.getElementById("screenshot-preview");
  preview.src           = URL.createObjectURL(file);
  preview.style.display = "block";

  document.getElementById("upload-area").style.display        = "none";
  document.getElementById("submit-payment-btn").style.display = "flex";
}

async function submitPayment() {
  if (!state.screenshotFile || !state.selectedMethod) {
    showToast("⚠️ ዘዴ ምረጡ እና ፎቶ ያስቀምጡ");
    return;
  }

  const btn     = document.getElementById("submit-payment-btn");
  const btnText = document.getElementById("submit-text");
  const spinner = document.getElementById("submit-spinner");

  btn.disabled            = true;
  btnText.style.display   = "none";
  spinner.style.display   = "inline-block";

  try {
    const formData = new FormData();
    formData.append("user_id",    state.userId);
    formData.append("username",   state.username  || "");
    formData.append("full_name",  state.fullName  || "");
    formData.append("method",     state.selectedMethod);
    formData.append("screenshot", state.screenshotFile);
    formData.append("init_data",  initData);

    const res  = await fetch("/api/payment", { method: "POST", body: formData });
    const data = await res.json();

    if (data.status === "ok") {
      state.orderId = data.order_id;
      document.getElementById("waiting-order-id").textContent = `#${data.order_id}`;
      showScreen("screen-waiting");
    } else {
      showToast("❌ ስህተት: " + (data.message || "እንደገና ይሞክሩ"));
      btn.disabled          = false;
      btnText.style.display = "inline";
      spinner.style.display = "none";
    }
  } catch {
    showToast("❌ ኔትወርክ ስህተት። እንደገና ይሞክሩ።");
    btn.disabled          = false;
    btnText.style.display = "inline";
    spinner.style.display = "none";
  }
}

// ══════════════════════════════════════════
// HELPERS
// ══════════════════════════════════════════
function escHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
