"""
Admin commands for VideoAI bot.

Subscription (Mini App payment flow):
  /pending              — list all pending payment orders
  /webverify <id>       — approve a Mini App payment order → activates user subscription
  /webreject <id>       — reject a Mini App payment order → notifies user
  /orderinfo <id>       — full details of any order

Instruction image (sent to user after verification):
  /setinstruction       — reply to a photo with this command to save it
  /clearinstruction     — remove saved instruction image
  /previewinstruction   — preview current instruction image

User management:
  /userinfo <user_id>   — show user record + orders
"""

import logging
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

import config
import database as db

logger = logging.getLogger(__name__)


# ── Guard ─────────────────────────────────────────────────────────────────────

def admin_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id not in config.ADMIN_IDS:
            await update.message.reply_text("⛔ You are not authorised.")
            return
        return await func(update, context)
    wrapper.__name__ = func.__name__
    return wrapper


# ── /pending ──────────────────────────────────────────────────────────────────

@admin_only
async def cmd_pending(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    orders = await db.get_pending_orders()
    if not orders:
        await update.message.reply_text("✅ No pending orders right now.")
        return

    lines = ["📋 *Pending Orders:*\n"]
    for o in orders:
        lines.append(
            f"🔹 *Order #{o['id']}*\n"
            f"   👤 @{o['username'] or 'N/A'} (ID: `{o['user_id']}`)\n"
            f"   💰 {o['price']} ETB via {o['payment_method'] or 'N/A'}\n"
            f"   🕐 {o['created_at']}\n"
            f"   👉 `/webverify {o['id']}` or `/webreject {o['id']}`\n"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


# ── /orderinfo <id> ───────────────────────────────────────────────────────────

@admin_only
async def cmd_orderinfo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /orderinfo <order_id>")
        return

    order = await db.get_order(int(context.args[0]))
    if not order:
        await update.message.reply_text("❌ Order not found.")
        return

    emoji = {"pending": "⏳", "verified": "✅", "rejected": "❌"}.get(order["status"], "❓")
    text = (
        f"{emoji} *Order #{order['id']}*\n\n"
        f"👤 @{order['username'] or 'N/A'} (ID: `{order['user_id']}`)\n"
        f"📛 Name: {order['full_name']}\n"
        f"💰 Price: {order['price']} ETB\n"
        f"💳 Method: {order['payment_method'] or 'N/A'}\n"
        f"📌 Status: {order['status'].upper()}\n"
        f"🕐 Created: {order['created_at']}\n"
    )
    if order.get("prompt"):
        text += f"📝 Prompt: `{order['prompt']}`\n"
    if order.get("service_link"):
        text += f"🔗 Link: {order['service_link']}\n"

    if order.get("screenshot_file_id"):
        await update.message.reply_photo(
            photo=order["screenshot_file_id"],
            caption=text,
            parse_mode="Markdown",
        )
    else:
        await update.message.reply_text(text, parse_mode="Markdown")


# ── /webverify <id> ───────────────────────────────────────────────────────────

@admin_only
async def cmd_webverify(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            "Usage: /webverify <order_id>\n"
            "This activates the user's subscription and notifies them."
        )
        return

    order_id = int(context.args[0])
    order    = await db.get_order(order_id)

    if not order:
        await update.message.reply_text(f"❌ Order #{order_id} not found.")
        return

    if order["status"] != "pending":
        await update.message.reply_text(
            f"⚠️ Order #{order_id} is already *{order['status'].upper()}*.",
            parse_mode="Markdown",
        )
        return

    # Mark order verified (no service link needed for Mini App — access is by subscription)
    await db.verify_order(order_id, service_link="mini_app_access")

    # Activate user subscription
    await db.set_user_sub_status(order["user_id"], "active")

    # Check for instruction image
    instruction_file_id = await db.get_setting("instruction_image_file_id")

    # Notify the user
    try:
        await context.bot.send_message(
            chat_id=order["user_id"],
            text=(
                "🎉 *ክፍያዎ ተረጋግጧል!*\n\n"
                "✅ ምዝገባዎ አሁን ንቁ ነው።\n\n"
                "🎬 VideoAI ለመጀመር /app ይጻፉ ወይም /start ይጻፉ።\n\n"
                "ስለተመዘገቡ እናመሰግናለን! 🙏"
            ),
            parse_mode="Markdown",
        )

        if instruction_file_id:
            await context.bot.send_photo(
                chat_id=order["user_id"],
                photo=instruction_file_id,
                caption=(
                    "📖 *እንዴት መጀመር እንደሚቻል*\n\n"
                    "በምስሉ ውስጥ ያሉትን ደረጃዎች ይከተሉ።"
                ),
                parse_mode="Markdown",
            )

        await update.message.reply_text(
            f"✅ Order #{order_id} verified — user subscription activated."
            + (" Instruction image sent." if instruction_file_id else "")
        )

    except Exception as exc:
        logger.error("Failed to message user %s: %s", order["user_id"], exc)
        await update.message.reply_text(
            f"✅ Order #{order_id} verified in DB, but couldn't reach the user (may have blocked bot)."
        )


# ── /webreject <id> ───────────────────────────────────────────────────────────

@admin_only
async def cmd_webreject(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /webreject <order_id>")
        return

    order_id = int(context.args[0])
    order    = await db.get_order(order_id)

    if not order:
        await update.message.reply_text(f"❌ Order #{order_id} not found.")
        return

    if order["status"] != "pending":
        await update.message.reply_text(
            f"⚠️ Order #{order_id} is already *{order['status'].upper()}*.",
            parse_mode="Markdown",
        )
        return

    await db.reject_order(order_id)
    await db.set_user_sub_status(order["user_id"], "none")

    try:
        await context.bot.send_message(
            chat_id=order["user_id"],
            text=(
                "❌ *ክፍያዎ ሊረጋገጥ አልቻለም።*\n\n"
                f"ትዕዛዝ #{order_id} ተቀባይነት አላገኘም።\n\n"
                "ችግር ካለ ድጋፋችንን ያነጋግሩ። "
                "እንደገና ለመሞከር /start ይጻፉ።"
            ),
            parse_mode="Markdown",
        )
    except Exception as exc:
        logger.error("Failed to message user %s: %s", order["user_id"], exc)

    await update.message.reply_text(f"🗑 Order #{order_id} rejected and user notified.")


# ── /userinfo <user_id> ───────────────────────────────────────────────────────

@admin_only
async def cmd_userinfo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Usage: /userinfo <telegram_user_id>")
        return

    user_id = int(context.args[0])
    user    = await db.get_user(user_id)

    if not user:
        await update.message.reply_text(f"❌ User {user_id} not found.")
        return

    orders = await db.get_user_orders(user_id)
    sub_label = {
        "none":    "❌ No subscription",
        "pending": "⏳ Payment pending",
        "active":  "✅ Active",
    }.get(user["sub_status"], user["sub_status"])

    text = (
        f"👤 *User Info*\n\n"
        f"ID: `{user['user_id']}`\n"
        f"Username: @{user['username'] or 'N/A'}\n"
        f"Name: {user['full_name']}\n"
        f"Free try used: {'Yes' if user['free_used'] else 'No'}\n"
        f"Subscription: {sub_label}\n"
        f"Orders: {len(orders)}\n"
    )
    await update.message.reply_text(text, parse_mode="Markdown")


# ── Instruction image commands ────────────────────────────────────────────────

@admin_only
async def cmd_setinstruction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    photo = None
    if update.message.photo:
        photo = update.message.photo[-1]
    elif update.message.reply_to_message and update.message.reply_to_message.photo:
        photo = update.message.reply_to_message.photo[-1]

    if not photo:
        await update.message.reply_text(
            "⚠️ Send a photo with caption /setinstruction, or reply to a photo."
        )
        return

    await db.set_setting("instruction_image_file_id", photo.file_id)
    await update.message.reply_text(
        "✅ Instruction image saved! Sent to users after payment verification."
    )


@admin_only
async def cmd_clearinstruction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    existing = await db.get_setting("instruction_image_file_id")
    if not existing:
        await update.message.reply_text("ℹ️ No instruction image is set.")
        return
    await db.set_setting("instruction_image_file_id", "")
    await update.message.reply_text("🗑 Instruction image cleared.")


@admin_only
async def cmd_previewinstruction(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    file_id = await db.get_setting("instruction_image_file_id")
    if not file_id:
        await update.message.reply_text("ℹ️ No instruction image set yet.")
        return
    await update.message.reply_photo(
        photo=file_id,
        caption="📖 Current instruction image sent to users after verification.",
    )


# ── /addvideo <slot> <url> ────────────────────────────────────────────────────

@admin_only
async def cmd_addvideo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Set the demo video URL for a preset prompt slot.
    Usage: /addvideo <slot 1-3> <url>
    Example: /addvideo 1 https://example.com/video.mp4
    """
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: /addvideo <slot> <url>\n"
            "Slots: 1, 2, or 3\n\n"
            "Example:\n/addvideo 1 https://example.com/sunset.mp4"
        )
        return

    try:
        slot = int(args[0])
    except ValueError:
        await update.message.reply_text("❌ Slot must be 1, 2, or 3.")
        return

    if slot not in (1, 2, 3):
        await update.message.reply_text("❌ Slot must be 1, 2, or 3.")
        return

    video_url = args[1].strip()
    if not video_url.startswith(("http://", "https://")):
        await update.message.reply_text("❌ URL must start with http:// or https://")
        return

    await db.set_preset_video_url(slot, video_url)
    preset = await db.get_preset_by_slot(slot)
    await update.message.reply_text(
        f"✅ *Slot {slot} video updated!*\n\n"
        f"📌 Label: {preset['prompt_label']}\n"
        f"🎬 URL: `{video_url}`",
        parse_mode="Markdown",
    )


# ── /listvideos ───────────────────────────────────────────────────────────────

@admin_only
async def cmd_listvideos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show all 3 preset prompt slots and their current video URLs."""
    presets = await db.get_all_presets()
    if not presets:
        await update.message.reply_text("❌ No presets found in DB.")
        return

    lines = ["🎬 *Preset Prompt Slots:*\n"]
    for p in presets:
        url_display = p["video_url"] or "_(not set)_"
        lines.append(
            f"*Slot {p['slot']}* — {p['prompt_label']}\n"
            f"   📝 `{p['prompt_text'][:60]}...`\n"
            f"   🔗 {url_display}\n"
            f"   👉 `/addvideo {p['slot']} <url>`\n"
        )
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


# ── Registration ──────────────────────────────────────────────────────────────

def register_admin_handlers(app: Application) -> None:
    app.add_handler(CommandHandler("pending",            cmd_pending))
    app.add_handler(CommandHandler("orderinfo",          cmd_orderinfo))
    app.add_handler(CommandHandler("webverify",          cmd_webverify))
    app.add_handler(CommandHandler("webreject",          cmd_webreject))
    app.add_handler(CommandHandler("userinfo",           cmd_userinfo))
    app.add_handler(CommandHandler("setinstruction",     cmd_setinstruction))
    app.add_handler(CommandHandler("clearinstruction",   cmd_clearinstruction))
    app.add_handler(CommandHandler("previewinstruction", cmd_previewinstruction))
    app.add_handler(CommandHandler("addvideo",           cmd_addvideo))
    app.add_handler(CommandHandler("listvideos",         cmd_listvideos))
