"""
VideoAI — Telegram Bot + Mini App backend.

Telegram bot handles:
  /start  — welcome message with button to open the Mini App
  /app    — direct link to open the Mini App
  Admin commands delegated to admin.py

Flask serves:
  GET  /                   — Mini App HTML
  GET  /static/*           — CSS / JS
  GET  /api/status         — user subscription status
  GET  /api/payment-info   — payment account details
  POST /api/generate       — handle free / paid generation request
  POST /api/payment        — receive screenshot + create order, notify admin
  GET  /health             — Render health check
"""

import asyncio
import io
import json
import logging
import os
import threading
import time
import urllib.request

from flask import Flask, jsonify, render_template, request
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import config
import database as db
from admin import register_admin_handlers

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared PTB application instance (set in main(), used by Flask routes)
# ---------------------------------------------------------------------------
ptb_app: Application | None = None

# ---------------------------------------------------------------------------
# Dedicated asyncio loop for database calls (runs in background thread)
# ---------------------------------------------------------------------------
db_loop: asyncio.AbstractEventLoop | None = None


def _run_db_loop(loop: asyncio.AbstractEventLoop) -> None:
    """Background thread to run the dedicated asyncio event loop for DB."""
    asyncio.set_event_loop(loop)
    loop.run_forever()


def run_async_db(coro):
    """Run an async database call and wait for result (safe from Flask routes)."""
    if db_loop is None:
        raise RuntimeError("db_loop not initialized")
    future = asyncio.run_coroutine_threadsafe(coro, db_loop)
    return future.result(timeout=10)

# ---------------------------------------------------------------------------
# Flask app
# ---------------------------------------------------------------------------
flask_app = Flask(__name__, template_folder="templates", static_folder="static")


# ══════════════════════════════════════════════════════════════════════════════
# Flask routes — Mini App pages
# ══════════════════════════════════════════════════════════════════════════════

@flask_app.route("/")
def index():
    """Serve the Mini App HTML."""
    return render_template("index.html")


@flask_app.route("/health")
def health():
    return jsonify({"status": "ok", "service": "videoai-telegram-bot"}), 200


# ── API: user status ──────────────────────────────────────────────────────────

@flask_app.route("/api/status")
def api_status():
    user_id = request.args.get("user_id", type=int)
    if not user_id:
        return jsonify({"status": "free"})
    try:
        status = run_async_db(db.get_user_status(user_id))
    except Exception as e:
        logger.error("api_status error: %s", e)
        return jsonify({"status": "free"})
    return jsonify({"status": status})


# ── API: payment account info ─────────────────────────────────────────────────

@flask_app.route("/api/payment-info")
def api_payment_info():
    return jsonify({
        "cbe_account":       config.CBE_ACCOUNT,
        "telebirr_account":  config.TELEBIRR_ACCOUNT,
        "account_name":      config.ACCOUNT_NAME,
        "price":             config.BASE_PRICE,
    })


# ── API: preset prompts ───────────────────────────────────────────────────────

@flask_app.route("/api/prompts")
def api_prompts():
    """Return all 3 preset prompt cards with their demo video URLs."""
    try:
        presets = run_async_db(db.get_all_presets())
    except Exception as e:
        logger.error("api_prompts error: %s", e)
        return jsonify({"prompts": []})
    return jsonify({"prompts": presets})


# ── API: generate ─────────────────────────────────────────────────────────────

@flask_app.route("/api/generate", methods=["POST"])
def api_generate():
    data      = request.get_json(force=True)
    user_id   = data.get("user_id")
    username  = data.get("username") or None
    full_name = data.get("full_name") or "Unknown"
    prompt    = (data.get("prompt") or "").strip()
    is_free   = bool(data.get("is_free", False))
    slot      = data.get("slot")  # which preset slot was selected (1-3)

    if not user_id or not prompt:
        return jsonify({"status": "error", "message": "user_id and prompt required"}), 400

    # Ensure user record exists
    run_async_db(db.get_or_create_user(user_id, username, full_name))
    status = run_async_db(db.get_user_status(user_id))

    # Enforce: if free try already used and not paid → payment required
    if status not in ("free", "paid"):
        return jsonify({"status": "payment_required"})

    if is_free and status == "free":
        # Consume the free try
        run_async_db(db.mark_free_used(user_id))

        # Get the trial video URL for this slot
        video_url = ""
        if slot:
            preset = run_async_db(db.get_preset_by_slot(int(slot)))
            if preset:
                video_url = preset.get("video_url", "")

        # Notify user via bot
        if ptb_app:
            msg = (
                f"🎬 *ቪዲዮ ትዕዛዝ ደርሷል!*\n\n"
                f"📝 Prompt: `{prompt}`\n\n"
                "⚙️ ቡድናችን ቪዲዮዎን ሲሰራ ቆይ። ሲጠናቀቅ እናሳውቅዎታል።\n\n"
                "_(ይህ የነፃ ሙከራ ትዕዛዝ ነው)_"
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    ptb_app.bot.send_message(chat_id=user_id, text=msg, parse_mode="Markdown"),
                    ptb_app.bot._connection._loop,
                ).result(timeout=10)
            except Exception as e:
                logger.warning("Could not message user %s: %s", user_id, e)

            admin_msg = (
                f"🆓 *ነፃ ሙከራ ትዕዛዝ*\n\n"
                f"👤 @{username or 'N/A'} (ID: `{user_id}`)\n"
                f"📝 Prompt: `{prompt}`"
            )
            for admin_id in config.ADMIN_IDS:
                try:
                    asyncio.run_coroutine_threadsafe(
                        ptb_app.bot.send_message(chat_id=admin_id, text=admin_msg, parse_mode="Markdown"),
                        ptb_app.bot._connection._loop,
                    ).result(timeout=10)
                except Exception as e:
                    logger.warning("Could not notify admin %s: %s", admin_id, e)

        return jsonify({
            "status": "ok",
            "message": "ቪዲዮ ትዕዛዝ ደርሷል! ሲጠናቀቅ በ Telegram እናሳውቅዎታል።",
            "video_url": video_url,
        })

    if status == "paid":
        if ptb_app:
            msg = (
                f"🎬 *አዲስ ቪዲዮ ትዕዛዝ!*\n\n"
                f"📝 Prompt: `{prompt}`\n\n"
                "⚙️ ቡድናችን ቪዲዮዎን ሲሰራ ቆይ። ሲጠናቀቅ እናሳውቅዎታል።"
            )
            try:
                asyncio.run_coroutine_threadsafe(
                    ptb_app.bot.send_message(chat_id=user_id, text=msg, parse_mode="Markdown"),
                    ptb_app.bot._connection._loop,
                ).result(timeout=10)
            except Exception as e:
                logger.warning("Could not message user %s: %s", user_id, e)

            admin_msg = (
                f"🎬 *የተከፈለ ቪዲዮ ትዕዛዝ*\n\n"
                f"👤 @{username or 'N/A'} (ID: `{user_id}`)\n"
                f"📝 Prompt: `{prompt}`"
            )
            for admin_id in config.ADMIN_IDS:
                try:
                    asyncio.run_coroutine_threadsafe(
                        ptb_app.bot.send_message(chat_id=admin_id, text=admin_msg, parse_mode="Markdown"),
                        ptb_app.bot._connection._loop,
                    ).result(timeout=10)
                except Exception as e:
                    logger.warning("Could not notify admin %s: %s", admin_id, e)

        return jsonify({
            "status": "ok",
            "message": "ቪዲዮ ትዕዛዝ ደርሷል! ሲጠናቀቅ በ Telegram እናሳውቅዎታል።",
        })

    return jsonify({"status": "payment_required"})


# ── API: payment screenshot submission ───────────────────────────────────────

@flask_app.route("/api/payment", methods=["POST"])
def api_payment():
    user_id   = request.form.get("user_id",   type=int)
    username  = request.form.get("username")  or None
    full_name = request.form.get("full_name") or "Unknown"
    method    = request.form.get("method")    or "Unknown"
    screenshot = request.files.get("screenshot")

    if not user_id or not screenshot:
        return jsonify({"status": "error", "message": "Missing fields"}), 400

    # Ensure user record
    run_async_db(db.get_or_create_user(user_id, username, full_name))

    # Create order in DB
    order_id = run_async_db(db.create_order(
        user_id=user_id,
        username=username,
        full_name=full_name,
        price=config.BASE_PRICE,
    ))

    # Mark user as pending
    run_async_db(db.set_user_sub_status(user_id, "pending"))

    # Read screenshot bytes and forward to admins via Telegram
    img_bytes = screenshot.read()

    admin_caption = (
        f"🔔 *አዲስ ክፍያ – ትዕዛዝ #{order_id}*\n\n"
        f"👤 @{username or 'N/A'} (ID: `{user_id}`)\n"
        f"📛 ስም: {full_name}\n"
        f"💳 ዘዴ: {method}\n"
        f"💰 መጠን: {config.BASE_PRICE} ብር\n\n"
        f"ትዕዛዙን ለማስተዳደር:\n"
        f"`/webverify {order_id}`\n"
        f"`/webreject {order_id}`"
    )

    tg_file_id = None
    if ptb_app:
        tg_loop = ptb_app.bot._connection._loop
        for admin_id in config.ADMIN_IDS:
            try:
                sent = asyncio.run_coroutine_threadsafe(
                    ptb_app.bot.send_photo(
                        chat_id=admin_id,
                        photo=io.BytesIO(img_bytes),
                        caption=admin_caption,
                        parse_mode="Markdown",
                    ),
                    tg_loop,
                ).result(timeout=15)
                if tg_file_id is None:
                    tg_file_id = sent.photo[-1].file_id
                logger.info("Admin %s notified for order #%s", admin_id, order_id)
            except Exception as e:
                logger.error("Could not notify admin %s: %s", admin_id, e)

    # Store Telegram file_id
    if tg_file_id:
        run_async_db(db.update_payment(order_id, method, tg_file_id))

    # Acknowledge user
    if ptb_app:
        try:
            asyncio.run_coroutine_threadsafe(
                ptb_app.bot.send_message(
                    chat_id=user_id,
                    text=(
                        "✅ *ስክሪንሾት ተቀብለናል!*\n\n"
                        f"📌 ትዕዛዝ ቁጥር: *#{order_id}*\n\n"
                        "⏳ ቡድናችን ክፍያዎን ካረጋገጠ በኋላ ያሳውቅዎታል። ትዕግሥትዎ ያድርጉ! 🙏"
                    ),
                    parse_mode="Markdown",
                ),
                ptb_app.bot._connection._loop,
            ).result(timeout=10)
        except Exception as e:
            logger.warning("Could not ack user %s: %s", user_id, e)

    return jsonify({"status": "ok", "order_id": order_id})


# ══════════════════════════════════════════════════════════════════════════════
# Self-ping to prevent Render free-tier spin-down
# ══════════════════════════════════════════════════════════════════════════════

def self_ping() -> None:
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "")
    if not render_url:
        logger.info("RENDER_EXTERNAL_URL not set — self-ping disabled.")
        return
    while True:
        time.sleep(600)
        try:
            urllib.request.urlopen(f"{render_url}/health", timeout=10)
            logger.info("Self-ping OK.")
        except Exception as e:
            logger.warning("Self-ping failed: %s", e)


def run_flask() -> None:
    port = int(os.environ.get("PORT", 10000))
    flask_app.run(host="0.0.0.0", port=port)


# ══════════════════════════════════════════════════════════════════════════════
# Telegram bot handlers
# ══════════════════════════════════════════════════════════════════════════════

def mini_app_keyboard() -> InlineKeyboardMarkup:
    """Button that opens the Mini App."""
    app_url = os.environ.get("RENDER_EXTERNAL_URL", "http://localhost:10000")
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "🎬 VideoAI ይክፈቱ",
            web_app=WebAppInfo(url=app_url),
        )
    ]])


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await db.get_or_create_user(
        user.id, user.username, user.full_name or user.first_name or "User"
    )
    await update.message.reply_text(
        f"👋 *እንኳን ደህና መጡ, {user.first_name}!*\n\n"
        "🎬 *VideoAI* — AI ቪዲዮ ፈጣሪ\n\n"
        "✨ አንድ ነፃ ቪዲዮ ትፈጥራለህ — ከዚያ ምዝገባ ያስፈልጋል።\n\n"
        "👇 ከታች ያለውን ቁልፍ ጫን ለመጀመር፦",
        parse_mode="Markdown",
        reply_markup=mini_app_keyboard(),
    )


async def cmd_app(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🎬 *VideoAI Mini App*\n\nቪዲዮ ለመፍጠር ከዚህ ይክፈቱ፦",
        parse_mode="Markdown",
        reply_markup=mini_app_keyboard(),
    )


async def cmd_mystatus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user    = update.effective_user
    status  = await db.get_user_status(user.id)
    orders  = await db.get_user_orders(user.id)

    label = {
        "free":             "✨ 1 ነፃ ሙከራ አለዎት",
        "pending":          "⏳ ክፍያ በማረጋገጥ ላይ",
        "paid":             "✅ ምዝገባ ንቁ ነው",
        "payment_required": "💳 ምዝገባ ያስፈልጋል",
    }.get(status, status)

    lines = [f"📊 *ሁኔታ:* {label}\n"]
    for o in orders[:5]:
        s_emoji = {"pending": "⏳", "verified": "✅", "rejected": "❌"}.get(o["status"], "❓")
        lines.append(f"{s_emoji} ትዕዛዝ #{o['id']} — {o['price']} ብር — {o['status']}")
        if o["status"] == "verified" and o.get("service_link"):
            lines.append(f"   🔗 {o['service_link']}")

    await update.message.reply_text(
        "\n".join(lines),
        parse_mode="Markdown",
        reply_markup=mini_app_keyboard(),
    )


async def fallback_msg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "🎬 VideoAI ለመጀመር /start ይጻፉ",
        reply_markup=mini_app_keyboard(),
    )


# ══════════════════════════════════════════════════════════════════════════════
# DB init hook
# ══════════════════════════════════════════════════════════════════════════════

async def post_init(app: Application) -> None:
    await db.init_db()
    logger.info("Database initialised.")
    logger.info("ADMIN_IDS: %s", config.ADMIN_IDS)
    if not config.ADMIN_IDS:
        logger.error("⚠️ ADMIN_IDS is empty — set it in Render environment variables!")


# ══════════════════════════════════════════════════════════════════════════════
# Main
# ══════════════════════════════════════════════════════════════════════════════

def main() -> None:
    global ptb_app, db_loop

    if not config.BOT_TOKEN:
        raise ValueError("BOT_TOKEN is not set.")

    # Start a dedicated asyncio loop for database calls (used by Flask routes)
    db_loop = asyncio.new_event_loop()
    threading.Thread(target=_run_db_loop, args=(db_loop,), daemon=True).start()
    logger.info("DB event loop started.")

    # Start Flask + self-ping in daemon threads before PTB claims the event loop
    threading.Thread(target=run_flask,  daemon=True).start()
    logger.info("Flask server started.")
    threading.Thread(target=self_ping,  daemon=True).start()

    # Explicitly create the asyncio event loop for PTB (required on Python 3.14)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    ptb_app = (
        Application.builder()
        .token(config.BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    ptb_app.add_handler(CommandHandler("start",    cmd_start))
    ptb_app.add_handler(CommandHandler("app",      cmd_app))
    ptb_app.add_handler(CommandHandler("mystatus", cmd_mystatus))

    register_admin_handlers(ptb_app)

    ptb_app.add_handler(MessageHandler(
        filters.TEXT & ~filters.COMMAND, fallback_msg
    ))

    logger.info("Bot is running…")
    ptb_app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
