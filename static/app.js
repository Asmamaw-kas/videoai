/* ══════════════════════════════════════════
   VideoAI Mini App — JavaScript
   Telegram WebApp SDK integration
══════════════════════════════════════════ */

const tg     = window.Telegram.WebApp;
const initData = tg.initData || "";
const user     = tg.initDataUnsafe?.user || {};

// ── State ─────────────────────────────────
let state = {
  userId:        user.id       || null,
  username:      user.username || null,
  fullName:      (user.first_name || "") + (user.last_name ? " " + user.last_name : ""),
  status:        "loading",   // loading | free | paid | pending
  selectedMethod: null,
  screenshotFile: null,
  orderId:        null,
  accountToCopy:  "",
};

// ── Init ──────────────────────────────────
tg.ready();
tg.expand();
tg.setHeaderColor("bg_color");
addToast();   // inject toast element

window.addEventListener("DOMContentLoaded", async () => {
  setupPromptCounter();
  await loadUserStatus();
});

// ── Toast helper ──────────────────────────
function addToast() {
  if (document.getElementById("toast")) return;
  const t = document.createElement("div");
  t.id = "toast";
  document.body.appendChild(t);
}

function showToast(msg, duration = 2500) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), duration);
}

// ── Prompt counter ─────────────────────────
function setupPromptCounter() {
  const ta  = document.getElementById("prompt-input");
  const cnt = document.getElementById("char-count");
  const btn = document.getElementById("generate-btn");

  ta.addEventListener("input", () => {
    const len = ta.value.length;
    cnt.textContent = len;
    btn.disabled = len < 10;
  });
}

// ── Screen switcher ───────────────────────
function showScreen(id) {
  document.querySelectorAll(".screen").forEach(s => s.classList.remove("active"));
  document.getElementById(id).classList.add("active");
  window.scrollTo(0, 0);
}

// ══════════════════════════════════════════
// LOAD USER STATUS from backend
// ══════════════════════════════════════════
async function loadUserStatus() {
  if (!state.userId) {
    // Not opened inside Telegram — show free for testing
    setStatus("free");
    return;
  }

  try {
    const res  = await fetch(`/api/status?user_id=${state.userId}`);
    const data = await res.json();
    setStatus(data.status);
  } catch (e) {
    console.error("Status load failed", e);
    setStatus("free");
  }
}

function setStatus(s) {
  state.status = s;

  // Hide all badges
  ["free-badge","paid-badge","pending-badge"].forEach(id => {
    document.getElementById(id).style.display = "none";
  });

  const btn = document.getElementById("generate-btn");

  if (s === "free") {
    document.getElementById("free-badge").style.display = "inline-block";
    btn.disabled = document.getElementById("prompt-input").value.length < 10;

  } else if (s === "paid") {
    document.getElementById("paid-badge").style.display = "inline-block";
    btn.disabled = document.getElementById("prompt-input").value.length < 10;

  } else if (s === "pending") {
    document.getElementById("pending-badge").style.display = "inline-block";
    btn.disabled = true;
    btn.querySelector("#btn-text").textContent = "⏳ ክፍያ በማረጋገጥ ላይ...";
  }
}

// ══════════════════════════════════════════
// GENERATE BUTTON
// ══════════════════════════════════════════
async function handleGenerate() {
  if (state.status === "pending") return;

  const prompt = document.getElementById("prompt-input").value.trim();
  if (prompt.length < 10) return;

  if (state.status === "free") {
    // Use the free try
    await runGenerate(prompt, true);

  } else if (state.status === "paid") {
    await runGenerate(prompt, false);

  } else {
    // Not loaded yet
    showScreen("screen-payment");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("generate-btn").addEventListener("click", handleGenerate);
});

async function runGenerate(prompt, isFree) {
  const btn     = document.getElementById("generate-btn");
  const btnText = document.getElementById("btn-text");
  const spinner = document.getElementById("btn-spinner");

  btn.disabled       = true;
  btnText.style.display  = "none";
  spinner.style.display  = "inline-block";

  try {
    const res = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_id:   state.userId,
        username:  state.username,
        full_name: state.fullName,
        prompt:    prompt,
        is_free:   isFree,
        init_data: initData,
      }),
    });

    const data = await res.json();

    if (data.status === "ok") {
      showResult(data.message || "ቪዲዮዎ ዝግጁ ነው!");
      if (isFree) setStatus("paid_required");   // used free try — next needs payment
      // After free try, reload status to reflect server truth
      await loadUserStatus();

    } else if (data.status === "payment_required") {
      showScreen("screen-payment");

    } else {
      showToast("❌ ስህተት ተፈጥሯል። እንደገና ይሞክሩ።");
    }

  } catch (e) {
    console.error(e);
    showToast("❌ ኔትወርክ ስህተት። እንደገና ይሞክሩ።");
  } finally {
    btn.disabled       = false;
    btnText.style.display  = "inline";
    spinner.style.display  = "none";
  }
}

function showResult(message) {
  const area = document.getElementById("result-area");
  document.getElementById("result-content").textContent = message;
  area.style.display = "block";
  area.scrollIntoView({ behavior: "smooth" });
}

function resetGenerator() {
  document.getElementById("result-area").style.display = "none";
  document.getElementById("prompt-input").value = "";
  document.getElementById("char-count").textContent = "0";
  document.getElementById("generate-btn").disabled = true;
}

// ══════════════════════════════════════════
// PAYMENT — method selection
// ══════════════════════════════════════════

// Payment info is injected by Flask via /api/payment-info
let paymentInfo = {};

async function loadPaymentInfo() {
  try {
    const res  = await fetch("/api/payment-info");
    paymentInfo = await res.json();
  } catch (e) {
    console.error("Could not load payment info", e);
  }
}

// Load on page ready
document.addEventListener("DOMContentLoaded", loadPaymentInfo);

function selectMethod(method) {
  state.selectedMethod = method;

  // Highlight selected card
  document.querySelectorAll(".method-card").forEach(c => c.classList.remove("selected"));
  document.getElementById(`method-${method.toLowerCase()}`).classList.add("selected");

  // Fill in account details
  const details = document.getElementById("payment-details");
  const label   = document.getElementById("detail-label");
  const account = document.getElementById("detail-account");
  const name    = document.getElementById("detail-name");
  const amount  = document.getElementById("detail-amount");

  if (method === "CBE") {
    label.textContent   = "የባንክ ቁጥር";
    account.textContent = paymentInfo.cbe_account  || "—";
    state.accountToCopy = paymentInfo.cbe_account  || "";
  } else {
    label.textContent   = "ስልክ ቁጥር";
    account.textContent = paymentInfo.telebirr_account || "—";
    state.accountToCopy = paymentInfo.telebirr_account || "";
  }

  name.textContent   = paymentInfo.account_name || "—";
  amount.textContent = `${paymentInfo.price || 490} ብር`;

  details.style.display = "block";
  document.getElementById("upload-section").style.display = "block";
}

function copyAccount() {
  if (!state.accountToCopy) return;
  navigator.clipboard.writeText(state.accountToCopy)
    .then(() => showToast("✅ ተቀድቷል!"))
    .catch(() => {
      // Fallback for environments without clipboard API
      showToast(state.accountToCopy);
    });
}

// ══════════════════════════════════════════
// SCREENSHOT PREVIEW & SUBMIT
// ══════════════════════════════════════════
function previewScreenshot(event) {
  const file = event.target.files[0];
  if (!file) return;

  state.screenshotFile = file;

  const preview = document.getElementById("screenshot-preview");
  preview.src = URL.createObjectURL(file);
  preview.style.display = "block";

  document.getElementById("upload-area").style.display = "none";
  document.getElementById("submit-payment-btn").style.display = "flex";
}

async function submitPayment() {
  if (!state.screenshotFile || !state.selectedMethod) {
    showToast("⚠️ ዘዴ ምረጡ እና ፎቶ ያስቀምጡ");
    return;
  }

  const submitBtn = document.getElementById("submit-payment-btn");
  const submitText   = document.getElementById("submit-text");
  const submitSpinner = document.getElementById("submit-spinner");

  submitBtn.disabled        = true;
  submitText.style.display  = "none";
  submitSpinner.style.display = "inline-block";

  try {
    const formData = new FormData();
    formData.append("user_id",    state.userId);
    formData.append("username",   state.username  || "");
    formData.append("full_name",  state.fullName  || "");
    formData.append("method",     state.selectedMethod);
    formData.append("screenshot", state.screenshotFile);
    formData.append("init_data",  initData);

    const res  = await fetch("/api/payment", {
      method: "POST",
      body: formData,
    });
    const data = await res.json();

    if (data.status === "ok") {
      state.orderId = data.order_id;
      document.getElementById("waiting-order-id").textContent = `#${data.order_id}`;
      showScreen("screen-waiting");
    } else {
      showToast("❌ ስህተት: " + (data.message || "እንደገና ይሞክሩ"));
      submitBtn.disabled          = false;
      submitText.style.display    = "inline";
      submitSpinner.style.display = "none";
    }

  } catch (e) {
    console.error(e);
    showToast("❌ ኔትወርክ ስህተት። እንደገና ይሞክሩ።");
    submitBtn.disabled          = false;
    submitText.style.display    = "inline";
    submitSpinner.style.display = "none";
  }
}
