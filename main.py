"""BIO GUARD - Telegram group protection bot.

All settings are kept in this file. Telegram Bot API cannot read member bios;
optional bio checks use the configured, authorized Telethon user session.
"""

import asyncio
import copy
import html
import json
import logging
import random
import re
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions,
    ReactionTypeEmoji,
)
from telegram.constants import ParseMode
from telegram.error import TelegramError
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ChatMemberHandler, ChatJoinRequestHandler, ContextTypes, filters,
)
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.users import GetFullUserRequest
from telethon.errors import FloodWaitError

try:
    from pymongo import MongoClient, ASCENDING
except ImportError:
    MongoClient, ASCENDING = None, 1

# MongoDB settings are declared beside BOT_TOKEN in BOT CONFIG below.
MONGODB_URI = ""
TAG_DEFAULT_DELAY = 2
TAG_MAX_DELAY = 30
TAG_TASKS = {}
TAG_CANCELLED = set()

# ==================== BOT CONFIG ====================
# Keep these variable names. Paste NEW credentials in the placeholders.
BOT_TOKEN = "9261746924:AAHIr32TSch3hPEQYx1VlrACLJHn5J5Ddzs"
MONGO_URL = "mongodb+srv://BIOLINKREMOVER:BIOLINKREMOVER@cluster0.dctouyj.mongodb.net/"  # MongoDB Atlas connection string for TagAll
OWNER_ID = 9282845729
BOT_USERNAME = "@BioGuard_Robot"  # existing configured username
API_ID = 33360675
API_HASH = "adbbd2f9d5c3f08a1a0e2f41361f38db"
STRING_SESSION = "PASTE_NEW_TELETHON_STRING_SESSION_HERE"
OWNER_URL = "https://t.me/drama_404x"
UPDATES_URL = "https://t.me/Dramaxabout"
SUPPORT_URL = "https://t.me/+XinwhTorHMQ5MjJh"
WELCOME_VIDEO_URL = "https://www.image2url.com/r2/default/videos/1797741596991-3d8b80b7-d822-48ed-9aab-d26fe1101ce3.mp4"
# Prefer the value pasted here; Render environment variables remain supported too.
MONGODB_URI = (
    os.getenv("MONGO_URL", "").strip()
    or (MONGO_URL.strip() if MONGO_URL and not MONGO_URL.startswith("PASTE_") else "")
    or os.getenv("MONGODB_URI", "").strip()
)
# ==================================================

DATA_FILE = Path("bioguard_data.json")
BIO_CACHE_TTL = 300
BIO_ERROR_CACHE_TTL = 30
DEFAULT_WARN_LIMIT = 3
DEFAULT_MUTE_DURATION = 1800
DEFAULT_WARNING_DELETE_SECONDS = 45

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("BIO_GUARD")

DEFAULTS = {
    "welcome_video": WELCOME_VIDEO_URL,
    "welcome_sticker": "",
    "welcome_video_disabled": False,
    "force_join": [],
    "groups": [],
    "channels": [],
    "users": [],
    "whitelist": [],
    "flagged_users": [],
    "protection": True,
    "broadcast_users": [],
    "group_settings": {},
    "bio_cache": {},
    "default_mute_duration": DEFAULT_MUTE_DURATION,
    "scheduled_unmutes": [],
    "join_requests": {},
    "join_captchas": {},
    "force_join_request_confirmations": {},
    "join_request_settings": {},
}


def load_data():
    if DATA_FILE.exists():
        try:
            loaded = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            for key, value in DEFAULTS.items():
                loaded.setdefault(key, copy.deepcopy(value))
            # Repair old/incomplete records without discarding existing settings.
            if not isinstance(loaded.get("group_settings"), dict):
                loaded["group_settings"] = {}
            # Restore the configured default welcome video for older data files
            # that had an empty value, while respecting an explicit /setwelcomevideo off.
            if not loaded.get("welcome_video") and not loaded.get("welcome_video_disabled"):
                loaded["welcome_video"] = WELCOME_VIDEO_URL
            return loaded
        except Exception:
            log.exception("Could not read data file; using safe defaults.")
    return copy.deepcopy(DEFAULTS)


data = load_data()


def save_data():
    temp = DATA_FILE.with_suffix(DATA_FILE.suffix + ".tmp")
    temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    temp.replace(DATA_FILE)


def is_owner(user_id: int) -> bool:
    return OWNER_ID != 0 and user_id == OWNER_ID


def valid_http_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def group_config(chat_id: int) -> dict:
    key = str(chat_id)
    cfg = data["group_settings"].setdefault(key, {})
    defaults = {
        "antilink": True,
        "antibio_link": True,
        "warn_limit": DEFAULT_WARN_LIMIT,
        "action": "mute",
        "mute_duration": int(data.get("default_mute_duration", DEFAULT_MUTE_DURATION)),
        "warning_delete_seconds": DEFAULT_WARNING_DELETE_SECONDS,
        "approved_users": [],
        "warnings": {},
        "broadcast_optin": False,
        "captcha_enabled": True,
        "auto_approve": False,
        "tag_delay": TAG_DEFAULT_DELAY,
    }
    changed = False
    for name, value in defaults.items():
        if name not in cfg:
            cfg[name] = copy.deepcopy(value)
            changed = True
    if changed:
        save_data()
    return cfg


def mention_html(user) -> str:
    name = html.escape(user.full_name or user.first_name or "User")
    return f'<a href="tg://user?id={user.id}">{name}</a>'


def start_keyboard():
    rows = [
        [InlineKeyboardButton("➕ Add Me To Your Group", url=f"https://t.me/{BOT_USERNAME.lstrip('@')}?startgroup=true")],
        [InlineKeyboardButton("🆘 Support", url=SUPPORT_URL), InlineKeyboardButton("📢 Updates", url=UPDATES_URL)],
        [InlineKeyboardButton("👑 Owner", url=OWNER_URL)],
    ]
    return InlineKeyboardMarkup(rows)


def force_join_keyboard(user_id: int, missing_items: list) -> InlineKeyboardMarkup:
    rows = []
    for item in missing_items:
        title = item.get("title", "Join Channel")
        if item.get("invite_url"):
            rows.append([InlineKeyboardButton(f"➕ {title}", url=item["invite_url"])])
        if item.get("is_private"):
            rows.append([InlineKeyboardButton("📨 I SENT REQUEST", callback_data=f"fsub_sent:{item['chat_id']}")])
    rows.append([InlineKeyboardButton("🔄 VERIFY MEMBERSHIP", callback_data="check_join")])
    return InlineKeyboardMarkup(rows)


async def is_private_force_join(item: dict, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if "is_private" in item:
        return bool(item["is_private"])
    try:
        target = await context.bot.get_chat(int(item["chat_id"]))
        item["is_private"] = not bool(target.username)
        save_data()
        return item["is_private"]
    except TelegramError:
        # Unknown entries are treated as public so normal membership checks remain strict.
        return False


async def missing_force_join(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> list:
    missing = []
    confirmations = data.setdefault("force_join_request_confirmations", {})
    user_confirmed = set(str(x) for x in confirmations.get(str(user_id), []))
    for item in data.get("force_join", []):
        chat_id = int(item["chat_id"])
        if await is_private_force_join(item, context):
            # For private invite links Telegram does not expose a reliable pending-request
            # status through getChatMember. The user confirms that they submitted the request.
            if str(chat_id) not in user_confirmed:
                missing.append(item)
            continue
        try:
            member = await context.bot.get_chat_member(chat_id, user_id)
            joined = member.status not in ("left", "kicked")
            if member.status == "restricted" and not getattr(member, "is_member", False):
                joined = False
            if not joined:
                missing.append(item)
        except TelegramError as exc:
            log.warning("Force-join check failed for %s: %s", item.get("title"), exc)
            missing.append(item)
    return missing


async def joined_all(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> bool:
    return not await missing_force_join(user_id, context)


def pending_join_for_user(user_id: int):
    for key, item in data.setdefault("join_requests", {}).items():
        if int(item.get("user_id", 0)) == int(user_id) and not item.get("approved"):
            return key, item
    return None, None


def captcha_keyboard(user_id: int, group_id: int, answer: int):
    choices = {answer, answer + random.choice([-3, -2, -1, 1, 2, 3])}
    while len(choices) < 4:
        choices.add(answer + random.randint(-8, 8))
    ordered = list(choices)
    random.shuffle(ordered)
    return InlineKeyboardMarkup([[InlineKeyboardButton(str(value), callback_data=f"captcha:{value}") for value in ordered]])


async def send_captcha_prompt(chat_id: int, user_id: int, group_id: int, context: ContextTypes.DEFAULT_TYPE):
    a, b = random.randint(2, 9), random.randint(1, 9)
    answer = a + b
    data.setdefault("join_captchas", {})[str(user_id)] = {
        "group_id": int(group_id), "answer": answer,
        "expires": int(datetime.now(timezone.utc).timestamp()) + 600,
    }
    save_data()
    await context.bot.send_message(
        chat_id=chat_id,
        text=("🤖 <b>I AM NOT A ROBOT</b>\n\n"
              "🧩 <b>Quick verification</b>\n"
              f"Solve this: <b>{a} + {b} = ?</b>\n\n"
              "Choose the correct answer to approve your group join request."),
        parse_mode=ParseMode.HTML,
        reply_markup=captcha_keyboard(user_id, group_id, answer),
    )


async def send_join_verification(chat_id: int, user, group_id: int, context: ContextTypes.DEFAULT_TYPE):
    cfg = group_config(group_id)
    # Reuse the existing welcome sticker/video configuration and preserve its settings.
    sticker = data.get("welcome_sticker", "")
    if sticker:
        try:
            await context.bot.send_sticker(chat_id=chat_id, sticker=sticker)
        except TelegramError:
            log.exception("Join-request welcome sticker failed")
    video = data.get("welcome_video", "")
    if video:
        try:
            await context.bot.send_video(
                chat_id=chat_id, video=video,
                caption=f"🦄 <b>Welcome {html.escape(user.first_name or 'there')}!</b>\n<blockquote>Complete verification to enter the group.</blockquote>",
                parse_mode=ParseMode.HTML,
            )
        except TelegramError:
            log.exception("Join-request welcome video failed")
    if not cfg.get("captcha_enabled", True):
        await context.bot.send_message(chat_id=chat_id,
            text="📨 <b>REQUEST RECEIVED</b>\n<blockquote>CAPTCHA is disabled for this group. Your join request is waiting for an administrator to review it.</blockquote>",
            parse_mode=ParseMode.HTML)
        return
    missing = await missing_force_join(user.id, context)
    if missing:
        await context.bot.send_message(
            chat_id=chat_id,
            text=("🛡️ <b>ONE QUICK STEP</b>\n<blockquote>Join or request access to the remaining channels below. \
For private channels/groups, tap <b>I SENT REQUEST</b> after submitting your request.</blockquote>"),
            parse_mode=ParseMode.HTML,
            reply_markup=force_join_keyboard(user.id, missing),
        )
        return
    await context.bot.send_message(
        chat_id=chat_id,
        text="🤖 <b>I AM NOT A ROBOT</b>\n<blockquote>Tap below and solve a quick maths CAPTCHA. Your group request will be approved after successful verification.</blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🤖 I AM NOT A ROBOT", callback_data=f"verify_join:{group_id}")]]),
    )


async def handle_join_request(update: Update, context: ContextTypes.DEFAULT_TYPE):
    request = update.chat_join_request
    if not request:
        return
    user, chat = request.from_user, request.chat
    # A join request to a configured private force-join target counts as the
    # requested action; do not start the protected-group CAPTCHA flow for it.
    force_item = next((x for x in data.get("force_join", []) if int(x.get("chat_id", 0)) == int(chat.id)), None)
    if force_item:
        confirmations = data.setdefault("force_join_request_confirmations", {})
        user_key = str(user.id)
        confirmed = set(str(x) for x in confirmations.get(user_key, []))
        confirmed.add(str(chat.id))
        confirmations[user_key] = sorted(confirmed)
        save_data()
        # Telegram provides a short-lived private-chat address on join-request
        # updates. Do not fall back to user.id: it does not grant DM permission.
        user_chat_id = getattr(request, "user_chat_id", None)
        if user_chat_id:
            try:
                await context.bot.send_message(
                    chat_id=user_chat_id,
                    text="📨 <b>PRIVATE FORCE-JOIN REQUEST RECEIVED</b>\n<blockquote>You can continue with the protected group's verification. You do not need to wait for this private request to be approved.</blockquote>",
                    parse_mode=ParseMode.HTML,
                )
            except TelegramError as exc:
                log.info("Could not DM force-join requester %s: %s", user.id, exc)
        else:
            log.info("No temporary DM address for force-join requester %s", user.id)
        log.info("Private force-join request received from %s for %s", user.id, chat.id)
        return
    key = f"{chat.id}:{user.id}"
    cfg = group_config(chat.id)
    if chat.type == "channel" and data.setdefault("join_request_settings", {}).get(str(chat.id), {}).get("auto_approve", False):
        try:
            await context.bot.approve_chat_join_request(chat_id=chat.id, user_id=user.id)
        except TelegramError:
            log.exception("Channel auto-approval failed")
        return
    if cfg.get("auto_approve", False) and not cfg.get("captcha_enabled", True):
        try:
            await context.bot.approve_chat_join_request(chat_id=chat.id, user_id=user.id)
        except TelegramError:
            log.exception("Group auto-approval failed")
        return
    # Telegram supplies user_chat_id specifically for contacting a join
    # requester for a limited period (normally 5 minutes). It is NOT the same
    # as user.id and must not be replaced with user.id as a DM fallback.
    user_chat_id = getattr(request, "user_chat_id", None)
    data.setdefault("join_requests", {})[key] = {
        "chat_id": int(chat.id), "user_id": int(user.id),
        "first_name": user.first_name or "User", "username": user.username or "",
        "date": int(datetime.now(timezone.utc).timestamp()), "approved": False,
        "dm_chat_id": int(user_chat_id) if user_chat_id else None,
        "invite_link": request.invite_link.invite_link if request.invite_link else "",
        "chat_title": chat.title or "the group",
        "dm_status": "pending" if user_chat_id else "unavailable",
    }
    save_data()
    bot_name = BOT_USERNAME.lstrip("@")
    start_url = f"https://t.me/{bot_name}?start=verify"
    if user_chat_id:
        try:
            await send_join_verification(int(user_chat_id), user, chat.id, context)
            data["join_requests"][key]["dm_status"] = "sent"
            data["join_requests"][key]["dm_sent_at"] = int(datetime.now(timezone.utc).timestamp())
            save_data()
            log.info("Join verification DM sent to %s for %s", user.id, chat.id)
            return
        except TelegramError as exc:
            data["join_requests"][key]["dm_status"] = "failed"
            data["join_requests"][key]["dm_error"] = str(exc)[:300]
            save_data()
            log.info("Could not DM join requester %s: %s", user.id, exc)
    else:
        log.info("Telegram did not provide user_chat_id for join requester %s", user.id)

    # Fallback only when Telegram did not provide the temporary address or
    # the DM attempt failed; the requester can then start the bot manually.
    try:
        await context.bot.send_message(
            chat_id=chat.id,
            text=f"{mention_html(user)} — tap the link and press Start to receive your verification DM: {start_url}",
            parse_mode=ParseMode.HTML,
        )
    except TelegramError:
        log.exception("Could not post the join-verification fallback in %s", chat.id)



async def send_welcome(chat_id: int, user, context: ContextTypes.DEFAULT_TYPE):
    safe_name = html.escape(user.first_name or "there")
    caption = (
        "🦄 <b>WELCOME TO BIO GUARD</b>\n"
        "<i>━━━━━━━━━━━━━━━━━━━━</i>\n\n"
        f"Hey <b>{safe_name}</b>! ✨\n"
        "<blockquote>" 
        "Your smart group-protection companion is now ready.\n\n"
        "🔗 <b>Anti-Link Shield</b> — filters unwanted links\n"
        "🧬 <b>Bio-Link Guard</b> — checks profile links when lookup is available\n"
        "⚙️ <b>Group Controls</b> — each group's admins manage their own settings\n"
        "🛡️ <b>Smart Moderation</b> — warnings and configurable actions"
        "</blockquote>\n"
        "<b>Clean groups. Safer communities. 💜</b>\n"
        "<i>Tap Help to explore your commands.</i>"
    )
    sticker = data.get("welcome_sticker", "")
    video = data.get("welcome_video", "")
    if sticker:
        try:
            await context.bot.send_sticker(chat_id=chat_id, sticker=sticker)
        except TelegramError:
            log.exception("Welcome sticker could not be sent")
    if video:
        try:
            await context.bot.send_video(
                chat_id=chat_id, video=video, caption=caption,
                parse_mode=ParseMode.HTML, reply_markup=start_keyboard(),
            )
            return
        except TelegramError:
            log.exception("Welcome video failed; sending text fallback")
    await context.bot.send_message(
        chat_id=chat_id, text=caption, parse_mode=ParseMode.HTML,
        reply_markup=start_keyboard(),
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user, chat, msg = update.effective_user, update.effective_chat, update.effective_message
    if not user or not chat or not msg:
        return
    if user.id not in data["users"]:
        data["users"].append(user.id)
        save_data()
    if chat.type == "private":
        try:
            await context.bot.set_message_reaction(chat.id, msg.message_id, reaction=[ReactionTypeEmoji("🦄")], is_big=True)
        except Exception:
            pass
        pending_key, pending_request = pending_join_for_user(user.id)
        if pending_request:
            try:
                await msg.reply_text("🦄 <b>Welcome back!</b>\n<blockquote>Resuming your pending group verification…</blockquote>", parse_mode=ParseMode.HTML)
                await send_join_verification(chat.id, user, int(pending_request["chat_id"]), context)
            except TelegramError:
                log.exception("Could not resume join verification")
            return
        loading = await msg.reply_text("🦄 <b>BIO GUARD</b>\n<blockquote>Checking your access <code>▰▱▱▱</code></blockquote>", parse_mode=ParseMode.HTML)
        await asyncio.sleep(0.25)
        missing = await missing_force_join(user.id, context)
        if missing:
            await loading.edit_text(
                "🦄 <b>ONE QUICK STEP!</b>\n<blockquote>Join every required public channel or submit a request to private channels/groups. Already-joined channels will not be shown.\n\nAfter joining/requesting, tap <b>VERIFY MEMBERSHIP</b>.</blockquote>",
                parse_mode=ParseMode.HTML, reply_markup=force_join_keyboard(user.id, missing),
            )
            return
        try:
            for frame in ("▰▰▱▱", "▰▰▰▱", "▰▰▰▰"):
                await loading.edit_text(f"🦄 <b>BIO GUARD</b>\n<blockquote>Membership verified\nLoading your welcome screen <code>{frame}</code></blockquote>", parse_mode=ParseMode.HTML)
                await asyncio.sleep(0.18)
            await loading.delete()
        except TelegramError:
            pass
        await send_welcome(chat.id, user, context)
    else:
        await msg.reply_text("🦄 <b>BIO GUARD IS ACTIVE</b>\n<blockquote>Protection is standing by in this group.\nUse /help to view group-admin commands.</blockquote>", parse_mode=ParseMode.HTML)


async def check_join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    user_id = query.from_user.id
    pending_key, pending_request = pending_join_for_user(user_id)
    missing = await missing_force_join(user_id, context)
    if missing:
        await query.answer("Please complete the remaining force-join steps first.", show_alert=True)
        try:
            await query.edit_message_text(
                "🛡️ <b>REMAINING CHANNELS</b>\n<blockquote>Only channels you have not joined/requested are shown.</blockquote>",
                parse_mode=ParseMode.HTML,
                reply_markup=force_join_keyboard(user_id, missing),
            )
        except TelegramError:
            pass
        return
    if pending_request:
        await query.answer("Force Join complete. Now verify the CAPTCHA.")
        await query.edit_message_text(
            "🤖 <b>READY FOR VERIFICATION</b>\n<blockquote>Tap the button below to solve the maths CAPTCHA.</blockquote>",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🤖 I AM NOT A ROBOT", callback_data=f"verify_join:{pending_request['chat_id']}")]]),
        )
        return
    await query.answer("Membership verified!", show_alert=False)
    try:
        await query.edit_message_text("🦄 <b>ACCESS VERIFIED</b>\n<blockquote>All required channels confirmed. Opening your welcome screen…</blockquote>", parse_mode=ParseMode.HTML)
    except TelegramError:
        pass
    await send_welcome(query.message.chat.id, query.from_user, context)


async def force_join_request_sent(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        chat_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer("Invalid request.", show_alert=True)
        return
    item = next((x for x in data.get("force_join", []) if int(x.get("chat_id", 0)) == chat_id), None)
    if not item or not await is_private_force_join(item, context):
        await query.answer("This is not a private force-join target.", show_alert=True)
        return
    confirmations = data.setdefault("force_join_request_confirmations", {})
    user_key = str(query.from_user.id)
    confirmed = set(str(x) for x in confirmations.get(user_key, []))
    confirmed.add(str(chat_id))
    confirmations[user_key] = sorted(confirmed)
    save_data()
    await query.answer("Request marked as sent. Continue to verification.")
    missing = await missing_force_join(query.from_user.id, context)
    try:
        await query.edit_message_reply_markup(reply_markup=force_join_keyboard(query.from_user.id, missing) if missing else InlineKeyboardMarkup([[InlineKeyboardButton("🔄 VERIFY MEMBERSHIP", callback_data="check_join")]]))
    except TelegramError:
        pass


async def begin_join_captcha(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        group_id = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer("Invalid verification.", show_alert=True)
        return
    key, pending = pending_join_for_user(query.from_user.id)
    if not pending or int(pending.get("chat_id", 0)) != group_id:
        await query.answer("No pending join request was found.", show_alert=True)
        return
    missing = await missing_force_join(query.from_user.id, context)
    if missing:
        await query.answer("Complete Force Join first.", show_alert=True)
        await query.edit_message_text("🛡️ <b>COMPLETE FORCE JOIN</b>", parse_mode=ParseMode.HTML, reply_markup=force_join_keyboard(query.from_user.id, missing))
        return
    await query.answer()
    a, b = random.randint(2, 9), random.randint(1, 9)
    answer = a + b
    data.setdefault("join_captchas", {})[str(query.from_user.id)] = {
        "group_id": group_id, "answer": answer,
        "expires": int(datetime.now(timezone.utc).timestamp()) + 600,
    }
    save_data()
    await query.edit_message_text(
        f"🤖 <b>I AM NOT A ROBOT</b>\n\n🧩 Solve: <b>{a} + {b} = ?</b>\n<blockquote>Select the correct answer to approve your join request.</blockquote>",
        parse_mode=ParseMode.HTML,
        reply_markup=captcha_keyboard(query.from_user.id, group_id, answer),
    )


async def captcha_answer(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    state = data.setdefault("join_captchas", {}).get(str(query.from_user.id))
    now = int(datetime.now(timezone.utc).timestamp())
    if not state or int(state.get("expires", 0)) < now:
        data.get("join_captchas", {}).pop(str(query.from_user.id), None)
        save_data()
        await query.answer("CAPTCHA expired. Start verification again.", show_alert=True)
        return
    try:
        chosen = int(query.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await query.answer("Invalid answer.", show_alert=True)
        return
    if chosen != int(state["answer"]):
        await query.answer("Incorrect answer. Try again.", show_alert=True)
        a, b = random.randint(2, 9), random.randint(1, 9)
        state["answer"] = a + b
        state["expires"] = now + 600
        save_data()
        await query.edit_message_text(
            f"🤖 <b>I AM NOT A ROBOT</b>\n\n❌ Incorrect answer.\nSolve: <b>{a} + {b} = ?</b>",
            parse_mode=ParseMode.HTML,
            reply_markup=captcha_keyboard(query.from_user.id, int(state["group_id"]), int(state["answer"])),
        )
        return
    group_id = int(state["group_id"])
    key = f"{group_id}:{query.from_user.id}"
    pending = data.setdefault("join_requests", {}).get(key)
    if not pending or pending.get("approved"):
        await query.answer("This join request is no longer pending.", show_alert=True)
        return
    missing = await missing_force_join(query.from_user.id, context)
    if missing:
        await query.answer("Force Join status changed. Complete it first.", show_alert=True)
        await query.edit_message_text("🛡️ <b>COMPLETE FORCE JOIN</b>", parse_mode=ParseMode.HTML, reply_markup=force_join_keyboard(query.from_user.id, missing))
        return
    try:
        await context.bot.approve_chat_join_request(chat_id=group_id, user_id=query.from_user.id)
        pending["approved"] = True
        pending["approved_at"] = now
        data.get("join_captchas", {}).pop(str(query.from_user.id), None)
        save_data()
        await query.answer("Verified! Join request approved.")
        invite_url = pending.get("invite_link", "")
        if not invite_url:
            try:
                target_chat = await context.bot.get_chat(group_id)
                invite_url = f"https://t.me/{target_chat.username}" if target_chat.username else ""
            except TelegramError:
                invite_url = ""
        markup = InlineKeyboardMarkup([[InlineKeyboardButton("🚀 JOIN GROUP", url=invite_url)]]) if invite_url else None
        await query.edit_message_text(
            "🎉 <b>VERIFICATION SUCCESSFUL!</b>\n<blockquote>Your verification is complete. Your join request has been approved. Welcome aboard! 💜</blockquote>",
            parse_mode=ParseMode.HTML, reply_markup=markup,
        )
    except TelegramError as exc:
        log.exception("Could not approve verified join request")
        await query.answer("Verification passed, but approval failed. Contact a group admin.", show_alert=True)


HELP_TEXT = (
    "🦄 <b>BIO GUARD — COMMAND GUIDE</b>\n"
    "<i>━━━━━━━━━━━━━━━━━━━━</i>\n\n"
    "<b>👤 EVERYONE</b>\n"
    "<code>/start</code> — open the bot\n"
    "<code>/help</code> — show this guide\n"
    "<code>/subscribe</code> — opt in to private updates\n"
    "<code>/unsubscribe</code> — opt out of private updates\n\n"
    "<b>🛡️ GROUP ADMINS</b> <i>(in your own group)</i>\n"
    "<code>/antilink on|off</code> — control message links\n"
    "<code>/antibiolink on|off</code> — control bio-link checks\n"
    "<code>/setwarn NUMBER</code> — set warning limit\n"
    "<code>/setaction mute|kick|ban</code> — choose action\n"
    "<code>/setmuteduration 30m</code> — set mute time\n"
    "<code>/setwarndel 45</code> — warning auto-delete seconds\n"
    "<code>/approve</code> — approve a user (reply to them)\n"
    "<code>/unapprove</code> — remove approval\n"
    "<code>/approvelist</code> — list approved users\n"
    "<code>/unwarn</code> — clear a user's warnings\n"
    "<code>/unmute</code> — unmute a user\n"
    "<code>/config</code> — view this group's settings\n"
    "<code>/autocaptcha on|off</code> — toggle join CAPTCHA\n"
    "<code>/autoapprove on|off</code> — auto-approve when CAPTCHA is off\n"
    "<code>/tagall MESSAGE</code> — tag saved active members\n"
    "<code>/utag MESSAGE</code> — tag non-admin members\n"
    "<code>/atag MESSAGE</code> — tag admins only\n"
    "<code>/tagdelay 2</code> — set delay (1–30 seconds)\n"
    "<code>/canceltags</code> — cancel active tagging\n\n"
    "<blockquote>Admin commands work separately in each group and are checked against that group's admins. The bot owner can manage every group.</blockquote>\n"
    "<i>For moderation, make the bot an admin with Delete Messages and Restrict Members permissions.</i>"
)


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(HELP_TEXT, parse_mode=ParseMode.HTML)


# -------------------- OWNER PANEL --------------------
def panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛡️ Global Protection: " + ("ON" if data["protection"] else "OFF"), callback_data="panel:protection")],
        [InlineKeyboardButton("🎬 Welcome Settings", callback_data="panel:welcome"), InlineKeyboardButton("🔗 Force Join", callback_data="panel:fsub")],
        [InlineKeyboardButton("⚙️ Group Defaults / Duration", callback_data="panel:defaults")],
        [InlineKeyboardButton("👥 Manage Group Settings", callback_data="panel:groups")],
        [InlineKeyboardButton("📣 Broadcast", callback_data="panel:broadcast")],
        [InlineKeyboardButton("🔄 Refresh", callback_data="panel:refresh")],
    ])


def panel_text():
    total_groups = len(data["groups"])
    total_users = len(data["users"])
    opted_users = len(data["broadcast_users"])
    return (
        "🛡️ <b>BIO GUARD CONTROL PANEL</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"👥 Users: <b>{total_users}</b>\n💬 Groups seen: <b>{total_groups}</b>\n"
        f"📣 Broadcast opted-in users: <b>{opted_users}</b>\n"
        f"🔗 Force-join channels: <b>{len(data['force_join'])}</b>\n"
        f"⏱️ Default mute duration: <b>{int(data.get('default_mute_duration', DEFAULT_MUTE_DURATION))}s</b>\n"
        f"🛡️ Global protection: <b>{'ON 🟢' if data['protection'] else 'OFF 🔴'}</b>\n"
        f"🎬 Welcome video: <b>{'Set' if data.get('welcome_video') else 'Not set'}</b>\n"
        f"🎟️ Welcome sticker: <b>{'Set' if data.get('welcome_sticker') else 'Not set'}</b>\n"
        "━━━━━━━━━━━━━━━━━━\nChoose a setting below. Existing welcome and force-join controls are retained."
    )


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("⛔ Only the bot owner can open this panel.")
        return
    await update.effective_message.reply_text(panel_text(), parse_mode=ParseMode.HTML, reply_markup=panel_keyboard())


async def panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_owner(q.from_user.id):
        await q.answer("Only the bot owner can use this panel.", show_alert=True)
        return
    await q.answer()
    key = q.data.split(":", 1)[1]
    if key == "protection":
        data["protection"] = not data["protection"]
        save_data()
        await q.edit_message_text(panel_text(), parse_mode=ParseMode.HTML, reply_markup=panel_keyboard())
    elif key == "refresh":
        await q.edit_message_text(panel_text(), parse_mode=ParseMode.HTML, reply_markup=panel_keyboard())
    elif key == "welcome":
        await q.edit_message_text(
            "🎬 <b>WELCOME SETTINGS</b>\n"
            f"Video: <b>{'Set' if data.get('welcome_video') else 'Not set'}</b>\n"
            f"Sticker: <b>{'Set' if data.get('welcome_sticker') else 'Not set'}</b>\n\n"
            "Use /setwelcomevideo URL or /setwelcomevideo off.\nReply to a sticker with /setsticker.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="panel:refresh")]]),
        )
    elif key == "fsub":
        items = data["force_join"]
        lines = ["🔗 <b>FORCE JOIN SETTINGS</b>"]
        lines += [f"{i}. {html.escape(x.get('title','Channel'))} — <code>{x.get('chat_id')}</code>" for i, x in enumerate(items, 1)]
        if not items:
            lines.append("No channels configured.")
        lines.append("\n/addfsub CHAT_ID INVITE_URL\n/removefsub CHAT_ID\n/fsublist")
        await q.edit_message_text("\n".join(lines), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data="panel:refresh")]]))
    elif key == "defaults":
        await q.edit_message_text(
            "⚙️ <b>GROUP DEFAULT CONTROLS</b>\n"
            f"Default warning limit: <b>{DEFAULT_WARN_LIMIT}</b>\n"
            f"Default mute duration: <b>{int(data.get('default_mute_duration', DEFAULT_MUTE_DURATION))}s</b>\n"
            f"Warning auto-delete: <b>{DEFAULT_WARNING_DELETE_SECONDS}s</b>\n\n"
            "Set a group's values with /setwarn 3, /setaction mute|kick|ban and /setmuteduration 30m.\n"
            "Per-group values are shown with /config.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("Set default mute duration", callback_data="panel:setduration")], [InlineKeyboardButton("⬅️ Back", callback_data="panel:refresh")]]),
        )
    elif key == "setduration":
        context.user_data["panel_wait"] = "default_duration"
        await q.edit_message_text("Send default mute duration, e.g. 30m, 2h or 45s.")
    elif key == "groups":
        groups = data.get("groups", [])
        rows = [[InlineKeyboardButton(str(gid), callback_data=f"panel:group:{gid}")] for gid in groups[:40]]
        rows.append([InlineKeyboardButton("⬅️ Back", callback_data="panel:refresh")])
        await q.edit_message_text("👥 <b>GROUP SETTINGS</b>\nChoose a group ID:", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
    elif key.startswith("group:"):
        gid = int(key.split(":", 1)[1])
        cfg = group_config(gid)
        context.user_data["panel_group_id"] = gid
        await q.edit_message_text(group_panel_text(gid, cfg), parse_mode=ParseMode.HTML, reply_markup=group_panel_keyboard(gid, cfg))
    elif key.startswith("gtoggle:"):
        _, setting, raw_gid = key.split(":", 2)
        gid = int(raw_gid); cfg = group_config(gid)
        cfg[setting] = not bool(cfg.get(setting)); save_data()
        await q.edit_message_text(group_panel_text(gid, cfg), parse_mode=ParseMode.HTML, reply_markup=group_panel_keyboard(gid, cfg))
    elif key.startswith("gaction:"):
        gid = int(key.split(":", 1)[1]); cfg = group_config(gid)
        actions = ["mute", "kick", "ban"]
        cfg["action"] = actions[(actions.index(cfg.get("action", "mute")) + 1) % len(actions)]
        save_data()
        await q.edit_message_text(group_panel_text(gid, cfg), parse_mode=ParseMode.HTML, reply_markup=group_panel_keyboard(gid, cfg))
    elif key.startswith("gsetwarn:"):
        gid = int(key.split(":", 1)[1]); context.user_data["panel_group_id"] = gid
        context.user_data["panel_wait"] = "group_warn"
        await q.edit_message_text(f"Send warning limit for group {gid} (1–20).")
    elif key.startswith("gsetduration:"):
        gid = int(key.split(":", 1)[1]); context.user_data["panel_group_id"] = gid
        context.user_data["panel_wait"] = "group_duration"
        await q.edit_message_text(f"Send mute duration for group {gid}, e.g. 30m or 2h.")
    elif key.startswith("gsetdelete:"):
        gid = int(key.split(":", 1)[1]); context.user_data["panel_group_id"] = gid
        context.user_data["panel_wait"] = "group_delete"
        await q.edit_message_text(f"Send warning-reply auto-delete seconds for group {gid} (10–120).")
    elif key == "broadcast":
        context.user_data["broadcast_state"] = "content"
        await q.edit_message_text("📣 Send the broadcast content now (text, photo, video or animation). Send /cancel to stop.")


def group_panel_text(gid: int, cfg: dict) -> str:
    return (
        f"👥 <b>GROUP SETTINGS</b> — <code>{gid}</code>\n"
        f"Antilink: <b>{'ON' if cfg['antilink'] else 'OFF'}</b>\n"
        f"Bio-link protection: <b>{'ON' if cfg['antibio_link'] else 'OFF'}</b>\n"
        f"Warning limit: <b>{cfg['warn_limit']}</b>\n"
        f"Action: <b>{cfg['action']}</b>\n"
        f"Mute duration: <b>{cfg['mute_duration']}s</b>\n"
        f"Warning auto-delete: <b>{cfg['warning_delete_seconds']}s</b>\n"
        f"Approved users: <b>{len(cfg['approved_users'])}</b>"
    )


def group_panel_keyboard(gid: int, cfg: dict):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Antilink: " + ("ON" if cfg['antilink'] else "OFF"), callback_data=f"panel:gtoggle:antilink:{gid}"),
         InlineKeyboardButton("Bio: " + ("ON" if cfg['antibio_link'] else "OFF"), callback_data=f"panel:gtoggle:antibio_link:{gid}")],
        [InlineKeyboardButton("Action: " + cfg['action'] + " (change)", callback_data=f"panel:gaction:{gid}")],
        [InlineKeyboardButton("Set warnings", callback_data=f"panel:gsetwarn:{gid}"),
         InlineKeyboardButton("Set mute duration", callback_data=f"panel:gsetduration:{gid}")],
        [InlineKeyboardButton("Set warning auto-delete", callback_data=f"panel:gsetdelete:{gid}")],
        [InlineKeyboardButton("⬅️ Groups", callback_data="panel:groups")],
    ])


async def parse_duration(value: str):
    match = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", value.lower())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2) or "s"
    multiplier = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    seconds = amount * multiplier
    return seconds if 1 <= seconds <= 31 * 86400 else None


async def panel_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    state = context.user_data.get("panel_wait")
    raw = (update.effective_message.text or "").strip()
    if state == "default_duration":
        seconds = await parse_duration(raw)
        if not seconds:
            await update.effective_message.reply_text("Invalid duration. Example: 30m or 2h.")
            return
        data["default_mute_duration"] = seconds
        save_data()
        context.user_data.pop("panel_wait", None)
        await update.effective_message.reply_text(f"✅ Default mute duration set to {seconds}s. New groups will use this default.")
        return
    if state in ("group_warn", "group_duration", "group_delete"):
        gid = int(context.user_data.get("panel_group_id", 0))
        cfg = group_config(gid)
        if state == "group_warn":
            if not raw.isdigit() or not 1 <= int(raw) <= 20:
                await update.effective_message.reply_text("Enter a number from 1 to 20."); return
            cfg["warn_limit"] = int(raw)
        elif state == "group_duration":
            seconds = await parse_duration(raw)
            if not seconds:
                await update.effective_message.reply_text("Invalid duration. Example: 30m or 2h."); return
            cfg["mute_duration"] = seconds
        else:
            if not raw.isdigit() or not 10 <= int(raw) <= 120:
                await update.effective_message.reply_text("Enter 10 to 120 seconds."); return
            cfg["warning_delete_seconds"] = int(raw)
        save_data(); context.user_data.pop("panel_wait", None)
        await update.effective_message.reply_text(group_panel_text(gid, cfg), parse_mode=ParseMode.HTML, reply_markup=group_panel_keyboard(gid, cfg))
        return
    await broadcast_input(update, context)


# -------------------- OWNER CONFIG COMMANDS --------------------
async def set_welcome_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setwelcomevideo VIDEO_URL or /setwelcomevideo off")
        return
    value = context.args[0]
    if value.lower() == "off":
        data["welcome_video"] = ""
        data["welcome_video_disabled"] = True
    elif valid_http_url(value):
        data["welcome_video"] = value
        data["welcome_video_disabled"] = False
    else:
        await update.effective_message.reply_text("Please provide a valid http/https URL.")
        return
    save_data()
    await update.effective_message.reply_text("✅ Welcome video setting updated.")


async def set_sticker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    msg = update.effective_message.reply_to_message
    if not msg or not msg.sticker:
        await update.effective_message.reply_text("Reply to a Telegram sticker with /setsticker.")
        return
    data["welcome_sticker"] = msg.sticker.file_id
    save_data()
    await update.effective_message.reply_text("✅ Welcome sticker saved.")


async def add_fsub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if len(context.args) < 2 or not context.args[0].lstrip("-").isdigit() or not valid_http_url(context.args[1]):
        await update.effective_message.reply_text("Usage: /addfsub CHAT_ID INVITE_URL")
        return
    chat_id, invite = int(context.args[0]), context.args[1]
    try:
        target = await context.bot.get_chat(chat_id)
        bot_member = await context.bot.get_chat_member(chat_id, (await context.bot.get_me()).id)
        if bot_member.status not in ("administrator", "creator"):
            await update.effective_message.reply_text("❌ Bot ko required channel/group mein admin banao, phir dobara try karo.")
            return
        item = {"chat_id": chat_id, "invite_url": invite, "title": target.title or target.username or str(chat_id), "is_private": not bool(target.username)}
        data["force_join"] = [x for x in data["force_join"] if int(x.get("chat_id", 0)) != chat_id]
        data["force_join"].append(item)
        save_data()
        await update.effective_message.reply_text(f"✅ Force Join added: {html.escape(item['title'])}", parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        await update.effective_message.reply_text(f"Couldn't verify that channel. Check chat ID, invite URL and bot admin access.\n{html.escape(str(exc))}", parse_mode=ParseMode.HTML)


async def remove_fsub(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await update.effective_message.reply_text("Usage: /removefsub CHAT_ID")
        return
    cid = int(context.args[0])
    before = len(data["force_join"])
    data["force_join"] = [x for x in data["force_join"] if int(x.get("chat_id", 0)) != cid]
    save_data()
    await update.effective_message.reply_text("✅ Removed." if len(data["force_join"]) < before else "That chat ID wasn't in the list.")


async def fsub_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not data["force_join"]:
        await update.effective_message.reply_text("No force-join channels configured.")
        return
    lines = ["🔗 <b>FORCE JOIN LIST</b>"]
    for i, item in enumerate(data["force_join"], 1):
        lines.append(f"{i}. {html.escape(item.get('title','Channel'))} — <code>{item.get('chat_id')}</code>")
    await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def protection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Legacy owner command retained alongside the interactive panel."""
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("⛔ Only the bot owner can change global protection.")
        return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /protection on|off")
        return
    data["protection"] = context.args[0].lower() == "on"
    save_data()
    await update.effective_message.reply_text("🛡️ Global protection " + ("enabled." if data["protection"] else "disabled."))


async def whitelist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("Usage: /whitelist USER_ID")
        return
    uid = int(context.args[0])
    if uid not in data["whitelist"]:
        data["whitelist"].append(uid)
        save_data()
    await update.effective_message.reply_text("✅ User added to global whitelist.")


# -------------------- GROUP ADMIN TOOLS --------------------
async def is_group_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    chat, user = update.effective_chat, update.effective_user
    if not chat or not user or chat.type not in ("group", "supergroup"):
        return False
    if is_owner(user.id):
        return True
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except TelegramError:
        return False


async def require_group_admin(update, context):
    if not await is_group_admin(update, context):
        await update.effective_message.reply_text("⛔ Ye command sirf group admins use kar sakte hain.")
        return False
    return True


async def antilink(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /antilink on|off"); return
    cfg = group_config(update.effective_chat.id)
    cfg["antilink"] = context.args[0].lower() == "on"; save_data()
    await update.effective_message.reply_text("🔗 Antilink " + ("enabled." if cfg["antilink"] else "disabled."))


async def antibio(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /antibiolink on|off"); return
    cfg = group_config(update.effective_chat.id)
    cfg["antibio_link"] = context.args[0].lower() == "on"; save_data()
    await update.effective_message.reply_text("🛡️ <b>BIO-LINK SETTING</b>\n<blockquote>🧬 Bio-link protection " + ("enabled." if cfg["antibio_link"] else "disabled.") + "</blockquote>")


async def setwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or not context.args[0].isdigit() or not 1 <= int(context.args[0]) <= 20:
        await update.effective_message.reply_text("Usage: /setwarn 3 (1–20)"); return
    cfg = group_config(update.effective_chat.id); cfg["warn_limit"] = int(context.args[0]); save_data()
    await update.effective_message.reply_text(f"✅ Warning limit set to {cfg['warn_limit']}.")


async def setwarndel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or not context.args[0].isdigit() or not 10 <= int(context.args[0]) <= 120:
        await update.effective_message.reply_text("Usage: /setwarndel 45 (10–120 seconds)"); return
    cfg = group_config(update.effective_chat.id); cfg["warning_delete_seconds"] = int(context.args[0]); save_data()
    await update.effective_message.reply_text(f"✅ Warning reply auto-delete set to {cfg['warning_delete_seconds']}s.")


async def setaction(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or context.args[0].lower() not in ("mute", "kick", "ban"):
        await update.effective_message.reply_text("Usage: /setaction mute|kick|ban"); return
    cfg = group_config(update.effective_chat.id); cfg["action"] = context.args[0].lower(); save_data()
    await update.effective_message.reply_text(f"✅ Action after {cfg['warn_limit']} warnings: {cfg['action']}.")


async def setmuteduration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args:
        await update.effective_message.reply_text("Usage: /setmuteduration 30m (examples: 45s, 30m, 2h, 1d)"); return
    seconds = await parse_duration(context.args[0])
    if not seconds:
        await update.effective_message.reply_text("Invalid duration. Use 45s, 30m, 2h or 1d."); return
    cfg = group_config(update.effective_chat.id); cfg["mute_duration"] = seconds; save_data()
    await update.effective_message.reply_text(f"✅ Auto-unmute duration set to {seconds}s.")


async def resolve_target(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reply = update.effective_message.reply_to_message
    if reply and reply.from_user:
        return reply.from_user
    if not context.args:
        return None
    raw = context.args[0]
    if raw.isdigit():
        try:
            member = await context.bot.get_chat_member(update.effective_chat.id, int(raw))
            return member.user
        except TelegramError:
            return None
    if raw.startswith("@"):
        client = context.application.bot_data.get("mtproto")
        if client:
            try:
                entity = await client.get_entity(raw)
                return entity
            except Exception as exc:
                log.warning("Could not resolve username %s: %s", raw, exc)
    return None


async def approve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    target = await resolve_target(update, context)
    if not target:
        await update.effective_message.reply_text("Reply to a user or use /approve USER_ID or @username."); return
    cfg = group_config(update.effective_chat.id)
    if target.id not in cfg["approved_users"]: cfg["approved_users"].append(target.id)
    save_data(); await update.effective_message.reply_text(f"✅ {mention_html(target)} approved in this group.", parse_mode=ParseMode.HTML)


async def unapprove(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    target = await resolve_target(update, context)
    if not target:
        await update.effective_message.reply_text("Reply to a user or use /unapprove USER_ID or @username."); return
    cfg = group_config(update.effective_chat.id)
    cfg["approved_users"] = [x for x in cfg["approved_users"] if x != target.id]
    save_data(); await update.effective_message.reply_text(f"✅ {mention_html(target)} removed from approved list.", parse_mode=ParseMode.HTML)


async def approvelist(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    cfg = group_config(update.effective_chat.id)
    if not cfg["approved_users"]:
        await update.effective_message.reply_text("No approved users in this group."); return
    lines = ["<b>APPROVED USERS</b>"] + [f"• <code>{uid}</code>" for uid in cfg["approved_users"]]
    await update.effective_message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)


async def unwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    target = await resolve_target(update, context)
    if not target:
        await update.effective_message.reply_text("Reply to a user or use /unwarn USER_ID or @username."); return
    cfg = group_config(update.effective_chat.id); cfg["warnings"].pop(str(target.id), None); save_data()
    await update.effective_message.reply_text(f"✅ Warnings reset for {mention_html(target)}.", parse_mode=ParseMode.HTML)


async def restore_chat_permissions(bot, chat_id: int, user_id: int):
    # Restore the group's own default permissions instead of granting extra rights.
    chat = await bot.get_chat(chat_id)
    permissions = chat.permissions
    if permissions is None:
        permissions = ChatPermissions(
            can_send_messages=True, can_send_audios=True, can_send_documents=True,
            can_send_photos=True, can_send_videos=True, can_send_video_notes=True,
            can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True,
            can_add_web_page_previews=True, can_invite_users=False,
        )
    await bot.restrict_chat_member(chat_id, user_id, permissions=permissions)


async def unmute_user(chat_id: int, user_id: int, context: ContextTypes.DEFAULT_TYPE):
    await restore_chat_permissions(context.bot, chat_id, user_id)


async def unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    target = await resolve_target(update, context)
    if not target:
        await update.effective_message.reply_text("Reply to a muted user or use /unmute USER_ID or @username."); return
    try:
        await unmute_user(update.effective_chat.id, target.id, context)
        await clear_scheduled_unmute(update.effective_chat.id, target.id)
        if context.job_queue:
            for job in context.job_queue.get_jobs_by_name(f"unmute:{update.effective_chat.id}:{target.id}"):
                job.schedule_removal()
        await update.effective_message.reply_text(f"🔊 {mention_html(target)} has been unmuted.", parse_mode=ParseMode.HTML)
    except TelegramError as exc:
        await update.effective_message.reply_text(f"Could not unmute user. Check bot's Restrict Members permission.\n{html.escape(str(exc))}", parse_mode=ParseMode.HTML)


async def config_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    cfg = group_config(update.effective_chat.id)
    await update.effective_message.reply_text(
        "🛡️ <b>THIS GROUP'S CONFIG</b>\n<blockquote>"
        f"Antilink: <b>{'ON' if cfg['antilink'] else 'OFF'}</b>\n"
        f"Bio-link protection: <b>{'ON' if cfg['antibio_link'] else 'OFF'}</b>\n"
        f"Warning limit: <b>{cfg['warn_limit']}</b>\n"
        f"Action: <b>{cfg['action']}</b>\n"
        f"Mute duration: <b>{cfg['mute_duration']}s</b>\n"
        f"Warning auto-delete: <b>{cfg['warning_delete_seconds']}s</b>\n"
        f"Broadcast opt-in: <b>{'ON' if cfg['broadcast_optin'] else 'OFF'}</b></blockquote>",
        parse_mode=ParseMode.HTML,
    )


async def broadcast_optin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_group_admin(update, context): return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text("Usage: /broadcastoptin on|off"); return
    cfg = group_config(update.effective_chat.id); cfg["broadcast_optin"] = context.args[0].lower() == "on"; save_data()
    await update.effective_message.reply_text("📣 Group broadcast opt-in " + ("enabled." if cfg["broadcast_optin"] else "disabled."))


async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    if uid not in data["broadcast_users"]: data["broadcast_users"].append(uid)
    save_data(); await update.effective_message.reply_text("✅ You opted in to BIO GUARD updates. Use /unsubscribe anytime.")


async def unsubscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    data["broadcast_users"] = [x for x in data["broadcast_users"] if x != uid]
    save_data(); await update.effective_message.reply_text("✅ You have been removed from the broadcast list.")


# -------------------- BROADCAST WIZARD --------------------
async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("⛔ Only owner can broadcast."); return
    context.user_data["broadcast_state"] = "content"
    context.user_data.pop("broadcast_message", None)
    await update.effective_message.reply_text("📣 Send text, photo, video or animation for broadcast. /cancel to stop.")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("broadcast_state", None); context.user_data.pop("broadcast_message", None)
    context.user_data.pop("panel_wait", None)
    await update.effective_message.reply_text("Cancelled.")


async def broadcast_input(update: Update, context: ContextTypes.DEFAULT_TYPE):
    state = context.user_data.get("broadcast_state")
    if not state or not is_owner(update.effective_user.id): return
    msg = update.effective_message
    if state == "content":
        if not (msg.text or msg.photo or msg.video or msg.animation):
            await msg.reply_text("Please send text, photo, video or animation."); return
        context.user_data["broadcast_message"] = (msg.chat_id, msg.message_id)
        context.user_data["broadcast_state"] = "button"
        await msg.reply_text("Optional URL button? Send `Button Text | https://example.com` or type `skip`.", parse_mode=ParseMode.MARKDOWN)
    elif state == "button":
        button = None
        value = (msg.text or "").strip()
        if value.lower() != "skip":
            if "|" not in value:
                await msg.reply_text("Format: Button Text | https://example.com (or `skip`)."); return
            label, url = [x.strip() for x in value.split("|", 1)]
            if not label or not valid_http_url(url):
                await msg.reply_text("Invalid button text or URL. Try again."); return
            button = {"text": label[:60], "url": url}
        context.user_data["broadcast_button"] = button
        context.user_data["broadcast_state"] = "confirm"
        source_chat, source_msg = context.user_data["broadcast_message"]
        markup = InlineKeyboardMarkup([[InlineKeyboardButton(button["text"], url=button["url"])]] ) if button else None
        await context.bot.copy_message(msg.chat_id, source_chat, source_msg, reply_markup=markup)
        await msg.reply_text("Preview above. Confirm broadcast?", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ Send", callback_data="broadcast:confirm"), InlineKeyboardButton("❌ Cancel", callback_data="broadcast:cancel")]
        ]))


async def broadcast_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_owner(q.from_user.id):
        await q.answer("Only owner can use this.", show_alert=True); return
    await q.answer()
    if q.data == "broadcast:cancel":
        context.user_data.pop("broadcast_state", None); context.user_data.pop("broadcast_message", None)
        await q.edit_message_text("Broadcast cancelled."); return
    source_chat, source_msg = context.user_data.get("broadcast_message", (None, None))
    if not source_chat:
        await q.edit_message_text("Broadcast draft expired. Start /broadcast again."); return
    button = context.user_data.get("broadcast_button")
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(button["text"], url=button["url"])]] ) if button else None
    # Owner broadcasts reach every known private user, group and tracked channel.
    # Telegram still requires users to have started the bot and the bot to be
    # an administrator in channels where it is expected to publish.
    targets = set(data["users"]) | set(data["broadcast_users"]) | set(data["groups"]) | set(data.get("channels", []))
    # Keep group configuration lookup in the broadcast path while no longer
    # requiring opt-in: every registered group is included as requested.
    for gid in data["groups"]:
        cfg = group_config(gid)
    sent = failed = 0
    for target in list(targets):
        try:
            await context.bot.copy_message(target, source_chat, source_msg, reply_markup=markup)
            sent += 1
        except TelegramError as exc:
            failed += 1
            log.info("Broadcast failed for %s: %s", target, exc)
    context.user_data.pop("broadcast_state", None); context.user_data.pop("broadcast_message", None); context.user_data.pop("broadcast_button", None)
    await q.edit_message_text(f"✅ Broadcast finished.\nSent: {sent}\nFailed: {failed}")


# -------------------- GROUP TRACKING + PROTECTION --------------------
async def track_group(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat and chat.type in ("group", "supergroup"):
        if chat.id not in data["groups"]:
            data["groups"].append(chat.id); save_data()
        group_config(chat.id)


async def track_channel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat and chat.type == "channel" and chat.id not in data.setdefault("channels", []):
        data["channels"].append(chat.id)
        save_data()


async def register_chat_on_bot_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    member = update.my_chat_member
    if not chat or not member:
        return
    new_status = member.new_chat_member.status
    if new_status not in ("member", "administrator"):
        return
    if chat.type in ("group", "supergroup"):
        if chat.id not in data.setdefault("groups", []):
            data["groups"].append(chat.id)
        group_config(chat.id)
        save_data()
    elif chat.type == "channel":
        if chat.id not in data.setdefault("channels", []):
            data["channels"].append(chat.id)
            save_data()


def bio_has_link_or_mention(about: str) -> bool:
    if not about:
        return False
    patterns = [
        r"https?\s*://|www\s*\.", r"(?:t\.me|telegram\.me)/",
        r"(?<![\w@])@[A-Za-z0-9_]{5,}",
        r"\b[A-Za-z0-9-]+\.(?:com|net|org|in|io|me|xyz|gg|co|app|site|info|dev)\b",
    ]
    return any(re.search(pattern, about, flags=re.I) for pattern in patterns)


def message_has_link_or_button(msg) -> bool:
    value = msg.text or msg.caption or ""
    pattern = re.compile(
        r"(?:https?://|www\.)\S+|(?:t\.me|telegram\.me)/\S+|"
        r"(?<![\w@])@[A-Za-z0-9_]{5,}|"
        r"\b(?:bit\.ly|tinyurl\.com|cutt\.ly|rb\.gy)/\S+|"
        r"\b[A-Za-z0-9-]+\.(?:com|net|org|in|io|me|xyz|gg|co|app|site|info|dev)\b",
        flags=re.I,
    )
    if pattern.search(value):
        return True
    entities = list(msg.entities or []) + list(msg.caption_entities or [])
    if any(getattr(entity, "type", "") in ("url", "text_link", "email") for entity in entities):
        return True
    markup = msg.reply_markup
    if markup and getattr(markup, "inline_keyboard", None):
        # Only URL buttons are links. Callback/game/pay buttons are not treated as links.
        return any(getattr(button, "url", None) for row in markup.inline_keyboard for button in row)
    return False


async def get_user_bio(user, context: ContextTypes.DEFAULT_TYPE):
    """Return True/False, or None when Telegram/MTProto cannot resolve the profile."""
    client = context.application.bot_data.get("mtproto")
    if client is None:
        return None
    now = int(datetime.now(timezone.utc).timestamp())
    cache_key = str(user.id)
    cached = data["bio_cache"].get(cache_key)
    if cached and now - int(cached.get("time", 0)) < int(cached.get("ttl", BIO_CACHE_TTL)):
        return bool(cached.get("has_link"))
    try:
        if user.username:
            entity = await client.get_entity("@" + user.username)
        else:
            entity = await client.get_entity(user.id)
        full = await client(GetFullUserRequest(entity))
        about = getattr(full.full_user, "about", "") or ""
        result = bio_has_link_or_mention(about)
        data["bio_cache"][cache_key] = {"has_link": result, "time": now, "ttl": BIO_CACHE_TTL}
        if result and user.id not in data["flagged_users"]:
            data["flagged_users"].append(user.id)
        elif not result and user.id in data["flagged_users"]:
            data["flagged_users"].remove(user.id)
        save_data()
        return result
    except FloodWaitError as exc:
        log.warning("Telethon bio lookup flood wait for %ss", exc.seconds)
        data["bio_cache"][cache_key] = {"has_link": False, "time": now, "ttl": BIO_ERROR_CACHE_TTL}
        save_data()
        return None
    except Exception as exc:
        log.debug("Bio lookup unavailable for user %s: %s", user.id, exc)
        data["bio_cache"][cache_key] = {"has_link": False, "time": now, "ttl": BIO_ERROR_CACHE_TTL}
        save_data()
        return None


async def delete_later(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    try:
        await context.bot.delete_message(job.data["chat_id"], job.data["message_id"])
    except TelegramError:
        pass


async def send_temporary_reply(msg, context, text, seconds):
    try:
        styled_text = "🛡️ <b>BIO GUARD NOTICE</b>\n<blockquote>" + text + "</blockquote>"
        try:
            reply = await context.bot.send_message(
                chat_id=msg.chat_id, text=styled_text, parse_mode=ParseMode.HTML,
                reply_to_message_id=msg.message_id, allow_sending_without_reply=True,
            )
        except TelegramError:
            reply = await context.bot.send_message(chat_id=msg.chat_id, text=styled_text, parse_mode=ParseMode.HTML)
        if context.job_queue:
            context.job_queue.run_once(delete_later, seconds, data={"chat_id": reply.chat_id, "message_id": reply.message_id})
    except TelegramError as exc:
        log.warning("Could not send moderation reply: %s", exc)


async def apply_action(chat_id: int, user, cfg: dict, context: ContextTypes.DEFAULT_TYPE):
    action = cfg.get("action", "mute")
    try:
        if action == "mute":
            until = datetime.now(timezone.utc) + timedelta(seconds=int(cfg.get("mute_duration", DEFAULT_MUTE_DURATION)))
            await context.bot.restrict_chat_member(chat_id, user.id, permissions=ChatPermissions(can_send_messages=False), until_date=until)
            duration = int(cfg.get("mute_duration", DEFAULT_MUTE_DURATION))
            due = int(datetime.now(timezone.utc).timestamp()) + duration
            data["scheduled_unmutes"] = [
                item for item in data.get("scheduled_unmutes", [])
                if not (int(item.get("chat_id", 0)) == chat_id and int(item.get("user_id", 0)) == user.id)
            ]
            data["scheduled_unmutes"].append({"chat_id": chat_id, "user_id": user.id, "unmute_at": due})
            save_data()
            if context.job_queue:
                context.job_queue.run_once(
                    auto_unmute_job, duration,
                    data={"chat_id": chat_id, "user_id": user.id}, name=f"unmute:{chat_id}:{user.id}",
                )
        elif action == "kick":
            await context.bot.ban_chat_member(chat_id, user.id)
            await context.bot.unban_chat_member(chat_id, user.id, only_if_banned=True)
        elif action == "ban":
            await context.bot.ban_chat_member(chat_id, user.id)
    except TelegramError as exc:
        log.warning("Could not apply %s to %s in %s: %s", action, user.id, chat_id, exc)


async def clear_scheduled_unmute(chat_id: int, user_id: int):
    data["scheduled_unmutes"] = [
        item for item in data.get("scheduled_unmutes", [])
        if not (int(item.get("chat_id", 0)) == chat_id and int(item.get("user_id", 0)) == user_id)
    ]
    save_data()


async def auto_unmute_job(context: ContextTypes.DEFAULT_TYPE):
    job = context.job
    try:
        await unmute_user(job.data["chat_id"], job.data["user_id"], context)
        await clear_scheduled_unmute(job.data["chat_id"], job.data["user_id"])
        log.info("Auto-unmuted %s in %s", job.data["user_id"], job.data["chat_id"])
    except TelegramError as exc:
        log.warning("Auto-unmute failed: %s", exc)


async def issue_warning(msg, user, cfg, context):
    key = str(user.id)
    cfg["warnings"][key] = int(cfg["warnings"].get(key, 0)) + 1
    count = cfg["warnings"][key]
    limit = int(cfg.get("warn_limit", DEFAULT_WARN_LIMIT))
    save_data()
    if count >= limit:
        cfg["warnings"][key] = 0
        save_data()
        await apply_action(msg.chat_id, user, cfg, context)
        action = cfg.get("action", "mute")
        extra = f" Action: <b>{action}</b>."
    else:
        extra = ""
    await send_temporary_reply(
        msg, context,
        f"⚠️ {mention_html(user)}, link detected. Warning <b>{count}/{limit}</b>.{extra}",
        int(cfg.get("warning_delete_seconds", DEFAULT_WARNING_DELETE_SECONDS)),
    )


async def handle_new_members(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat, msg = update.effective_chat, update.effective_message
    if not chat or chat.type not in ("group", "supergroup") or not msg:
        return
    await track_group(update, context)
    cfg = group_config(chat.id)
    for member in (msg.new_chat_members or []):
        await remember_group_member(chat.id, member, "member", "active")
    if not data["protection"] or not cfg["antibio_link"]:
        return
    for member in (msg.new_chat_members or []):
        if member.is_bot or member.id in data["whitelist"] or member.id in cfg["approved_users"]:
            continue
        try:
            status = await context.bot.get_chat_member(chat.id, member.id)
            if status.status in ("administrator", "creator"):
                continue
        except TelegramError:
            pass
        bio = await get_user_bio(member, context)
        if bio is True:
            log.info("Bio link detected for newly joined member %s", member.id)


async def moderate_group_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not msg or not chat or not user or chat.type not in ("group", "supergroup"):
        return
    await track_group(update, context)
    if not user.is_bot:
        role = "member"
        try:
            current_member = await context.bot.get_chat_member(chat.id, user.id)
            if current_member.status in ("administrator", "creator"):
                role = "admin"
        except TelegramError:
            pass
        await remember_group_member(chat.id, user, role, "active")
    cfg = group_config(chat.id)
    if not data["protection"] or user.is_bot or user.id in data["whitelist"] or user.id in cfg["approved_users"]:
        return
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status in ("administrator", "creator"):
            return
    except TelegramError:
        pass

    # Bio-linked users are blocked from posting in this group while antibio is on.
    if cfg["antibio_link"]:
        bio_flagged = user.id in data["flagged_users"]
        bio_result = await get_user_bio(user, context)
        if bio_result is True or bio_flagged:
            try:
                await msg.delete()
            except TelegramError as exc:
                log.warning("Could not delete bio-link user's message: %s", exc)
            await send_temporary_reply(
                msg, context,
                f"🚫 {mention_html(user)}, please remove the link/username from your Telegram bio, then contact an admin.",
                int(cfg.get("warning_delete_seconds", DEFAULT_WARNING_DELETE_SECONDS)),
            )
            return

    if cfg["antilink"] and message_has_link_or_button(msg):
        try:
            await msg.delete()
        except TelegramError as exc:
            log.warning("Could not delete link message: %s", exc)
        await issue_warning(msg, user, cfg, context)



# ==================== ADVANCED TAGALL + JOIN APPROVAL ====================
_MONGO_CLIENT = None
_MONGO_COLLECTION = None
_MONGO_INDEX_READY = False

def _mongo_collection():
    global _MONGO_CLIENT, _MONGO_COLLECTION, _MONGO_INDEX_READY
    if MongoClient is None or not MONGODB_URI:
        return None
    if _MONGO_COLLECTION is not None:
        return _MONGO_COLLECTION
    if _MONGO_CLIENT is None:
        _MONGO_CLIENT = MongoClient(
            MONGODB_URI, serverSelectionTimeoutMS=7000, connectTimeoutMS=7000,
            retryWrites=True, appname="BIO-GUARD-TagAll",
        )
    # Do not require a database name in the URI; use bio_guard by default.
    try:
        db = _MONGO_CLIENT.get_default_database()
    except Exception:
        db = None
    if db is None:
        db = _MONGO_CLIENT["bio_guard"]
    col = db["group_members"]
    if not _MONGO_INDEX_READY:
        _MONGO_CLIENT.admin.command("ping")
        col.create_index([("group_id", ASCENDING), ("user_id", ASCENDING)], unique=True)
        col.create_index([("group_id", ASCENDING), ("status", ASCENDING)])
        _MONGO_INDEX_READY = True
    _MONGO_COLLECTION = col
    return col

def _upsert_member_sync(doc):
    col = _mongo_collection()
    if col is None:
        return False
    col.update_one(
        {"group_id": int(doc["group_id"]), "user_id": int(doc["user_id"])},
        {"$set": doc}, upsert=True,
    )
    return True

def _active_members_sync(group_id):
    col = _mongo_collection()
    if col is None:
        return []
    cursor = col.find(
        {"group_id": int(group_id), "status": "active"},
        {"_id": 0, "user_id": 1, "username": 1, "first_name": 1, "last_name": 1, "role": 1},
    ).sort("user_id", ASCENDING)
    return list(cursor)

def _member_doc(chat_id, user, role="member", status="active"):
    return {
        "group_id": int(chat_id), "user_id": int(user.id),
        "username": user.username or "", "first_name": user.first_name or "",
        "last_name": user.last_name or "", "role": role, "status": status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

async def remember_group_member(chat_id, user, role="member", status="active"):
    if not user or getattr(user, "is_bot", False):
        return
    try:
        await asyncio.to_thread(_upsert_member_sync, _member_doc(chat_id, user, role, status))
    except Exception:
        log.exception("Could not save group member %s in MongoDB", getattr(user, "id", "unknown"))

async def track_member_update(update: Update, context: ContextTypes.DEFAULT_TYPE):
    cm = update.chat_member
    if not cm or cm.chat.type not in ("group", "supergroup"):
        return
    member = cm.new_chat_member
    user = member.user
    status = member.status
    active = status not in ("left", "kicked")
    role = "admin" if status in ("administrator", "creator") else "member"
    await remember_group_member(cm.chat.id, user, role, "active" if active else "inactive")

async def _admin(chat_id, user_id, context):
    try: return (await context.bot.get_chat_member(chat_id, user_id)).status in ("administrator", "creator")
    except TelegramError: return False

async def _tag_command(update, context, mode="all"):
    msg, chat, user = update.effective_message, update.effective_chat, update.effective_user
    if not chat or chat.type not in ("group", "supergroup"):
        await msg.reply_text("This command works in groups only.")
        return
    if not user or not await _admin(chat.id, user.id, context):
        await msg.reply_text("Only this group's admins can use TagAll.")
        return
    if not context.args:
        await msg.reply_text("Usage: /tagall your message")
        return
    if not MONGODB_URI or MongoClient is None:
        await msg.reply_text("TagAll database is not configured. Add your MongoDB URL to MONGO_URL below BOT_TOKEN in main.py.")
        return

    gid = int(chat.id)
    if gid in TAG_TASKS and not TAG_TASKS[gid].done():
        await msg.reply_text("A tagging task is already running in this group.")
        return

    TAG_CANCELLED.discard(gid)
    supplied = html.escape(" ".join(context.args))
    delay = max(1, min(TAG_MAX_DELAY, int(group_config(gid).get("tag_delay", TAG_DEFAULT_DELAY))))

    async def runner():
        sent = 0
        try:
            members = await asyncio.to_thread(_active_members_sync, gid)
            if mode == "users":
                members = [item for item in members if item.get("role") != "admin"]
            elif mode == "admins":
                members = [item for item in members if item.get("role") == "admin"]

            # Deduplicate and split into Telegram-safe messages. Mentioning in
            # batches avoids one-message-per-member spam and stays below limits.
            unique = {}
            for item in members:
                try:
                    uid = int(item["user_id"])
                except (KeyError, TypeError, ValueError):
                    continue
                unique[uid] = item

            if not unique:
                await context.bot.send_message(
                    chat_id=gid,
                    text=("No saved members are available for TagAll yet. MongoDB only learns "
                          "members after the bot receives their join/member update or they send "
                          "a message while the bot is present. Existing silent members cannot "
                          "be enumerated by Telegram's Bot API."),
                )
                return

            chunks = []
            current = []
            current_len = 0
            for uid, item in unique.items():
                name = html.escape(item.get("first_name") or item.get("username") or "Member")
                mention = f'<a href="tg://user?id={uid}">{name}</a>'
                if current and (len(current) >= 15 or current_len + len(mention) + 1 > 2800):
                    chunks.append(current)
                    current, current_len = [], 0
                current.append(mention)
                current_len += len(mention) + 1
            if current:
                chunks.append(current)

            total = len(unique)
            for index, chunk in enumerate(chunks, start=1):
                if gid in TAG_CANCELLED:
                    break
                text = f"<blockquote>{supplied}</blockquote>\n" + " | ".join(chunk)
                try:
                    await context.bot.send_message(chat_id=gid, text=text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                    sent += len(chunk)
                except TelegramError as exc:
                    retry = getattr(exc, "retry_after", None)
                    if retry:
                        await asyncio.sleep(min(float(retry) + 1, 60))
                        if gid in TAG_CANCELLED:
                            break
                        try:
                            await context.bot.send_message(chat_id=gid, text=text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)
                            sent += len(chunk)
                        except TelegramError:
                            log.exception("TagAll batch %s failed in %s", index, gid)
                    else:
                        log.exception("TagAll batch %s failed in %s", index, gid)
                if index < len(chunks) and gid not in TAG_CANCELLED:
                    await asyncio.sleep(delay)

            status = "cancelled" if gid in TAG_CANCELLED else "completed"
            await context.bot.send_message(chat_id=gid, text=f"Tagging {status}. Mentioned {sent} of {total} saved members.")
        except Exception:
            log.exception("TagAll task failed")
            try:
                await context.bot.send_message(chat_id=gid, text="Tagging stopped because of a database or Telegram error. Check the Render logs and MongoDB URL.")
            except TelegramError:
                pass
        finally:
            TAG_CANCELLED.discard(gid)
            TAG_TASKS.pop(gid, None)

    TAG_TASKS[gid] = asyncio.create_task(runner())
    await msg.reply_text("TagAll started. Saved members will be mentioned in batches. Use /canceltags to stop it.")

async def tagall_cmd(u,c): await _tag_command(u,c,"all")
async def utag_cmd(u,c): await _tag_command(u,c,"users")
async def atag_cmd(u,c): await _tag_command(u,c,"admins")

async def tagdelay_cmd(update, context):
    chat,user,msg=update.effective_chat,update.effective_user,update.effective_message
    if not chat or chat.type not in ("group","supergroup"): return
    if not await _admin(chat.id,user.id,context): await msg.reply_text("Only group admins can change the tag delay."); return
    if len(context.args)!=1 or not context.args[0].isdigit() or not 1<=int(context.args[0])<=TAG_MAX_DELAY:
        await msg.reply_text("Usage: /tagdelay 2 (1–30 seconds)"); return
    group_config(chat.id)["tag_delay"]=int(context.args[0]); save_data(); await msg.reply_text("Tag delay updated for this group.")

async def canceltags_cmd(update, context):
    chat,user=update.effective_chat,update.effective_user
    if not chat or chat.type not in ("group","supergroup"): return
    if not await _admin(chat.id,user.id,context): await update.effective_message.reply_text("Only group admins can cancel tagging."); return
    TAG_CANCELLED.add(int(chat.id)); await update.effective_message.reply_text("Cancellation requested.")

async def autocaptcha_cmd(update, context):
    chat,user=update.effective_chat,update.effective_user
    if not chat or chat.type not in ("group","supergroup") or not await _admin(chat.id,user.id,context):
        await update.effective_message.reply_text("Only group admins can change this setting."); return
    if len(context.args)!=1 or context.args[0].lower() not in ("on","off"):
        await update.effective_message.reply_text("Usage: /autocaptcha on|off"); return
    cfg=group_config(chat.id); cfg["captcha_enabled"]=context.args[0].lower()=="on"
    if cfg["captcha_enabled"]: cfg["auto_approve"]=False
    save_data(); await update.effective_message.reply_text("Join CAPTCHA is "+("ON" if cfg["captcha_enabled"] else "OFF"))

async def autoapprove_cmd(update, context):
    chat,user=update.effective_chat,update.effective_user
    if not chat or chat.type not in ("group","supergroup") or not await _admin(chat.id,user.id,context):
        await update.effective_message.reply_text("Only group admins can change this setting."); return
    if len(context.args)!=1 or context.args[0].lower() not in ("on","off"):
        await update.effective_message.reply_text("Usage: /autoapprove on|off"); return
    cfg=group_config(chat.id)
    if context.args[0].lower()=="on" and cfg.get("captcha_enabled",True):
        await update.effective_message.reply_text("Turn CAPTCHA off first with /autocaptcha off. CAPTCHA takes priority."); return
    cfg["auto_approve"]=context.args[0].lower()=="on"; save_data()
    await update.effective_message.reply_text("Auto-approval "+("enabled" if cfg["auto_approve"] else "disabled")+" for this chat.")



async def channelautoapprove_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Configure auto-approval for a channel after verifying the caller is its admin."""
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    target_chat_id = None
    setting = None

    # In the channel itself: /channelautoapprove on|off
    if chat and chat.type == "channel" and len(context.args) == 1:
        target_chat_id = int(chat.id)
        setting = context.args[0].lower()
    # In private chat: /channelautoapprove CHANNEL_ID on|off
    elif chat and chat.type == "private" and len(context.args) == 2:
        try:
            target_chat_id = int(context.args[0])
        except (TypeError, ValueError):
            await msg.reply_text("Invalid channel ID. Example: /channelautoapprove -1001234567890 on")
            return
        setting = context.args[1].lower()
    else:
        await msg.reply_text(
            "Usage in channel: /channelautoapprove on|off\\n"
            "Or in private chat: /channelautoapprove CHANNEL_ID on|off"
        )
        return

    if setting not in ("on", "off"):
        await msg.reply_text("Use on or off.")
        return

    # Verify the caller is an administrator in the target channel.
    try:
        member = await context.bot.get_chat_member(target_chat_id, user.id)
    except TelegramError:
        await msg.reply_text(
            "I could not verify your channel admin status. Make sure the bot is an admin "
            "in that channel and use its numeric channel ID."
        )
        return

    if member.status not in ("administrator", "creator"):
        await msg.reply_text("Only that channel's administrators can change auto-approval.")
        return

    # Verify that the bot itself can manage join requests in the target channel.
    try:
        bot_member = await context.bot.get_chat_member(target_chat_id, context.bot.id)
        if bot_member.status != "administrator":
            await msg.reply_text("The bot must be a channel administrator with Manage Join Requests permission.")
            return
        bot_rights = bot_member
        if hasattr(bot_rights, "can_invite_users") and not bot_rights.can_invite_users:
            await msg.reply_text("Enable 'Invite Users / Manage Join Requests' for the bot in channel admin permissions.")
            return
    except TelegramError:
        await msg.reply_text("I could not verify the bot's channel permissions. Check its admin access.")
        return

    settings = data.setdefault("join_request_settings", {})
    settings[str(target_chat_id)] = {
        **settings.get(str(target_chat_id), {}),
        "auto_approve": setting == "on",
    }
    save_data()
    await msg.reply_text(
        f"Channel auto-approval {'enabled' if setting == 'on' else 'disabled'} "
        f"for {target_chat_id}."
    )


# -------------------- STARTUP / SHUTDOWN --------------------
async def post_init(app: Application):
    if API_ID and API_HASH and STRING_SESSION and not API_HASH.startswith("PASTE_") and not STRING_SESSION.startswith("PASTE_"):
        try:
            client = TelegramClient(StringSession(STRING_SESSION), API_ID, API_HASH)
            await client.start()
            if not await client.is_user_authorized():
                raise RuntimeError("Telethon session is not authorized")
            app.bot_data["mtproto"] = client
            log.info("MTProto bio lookup connected.")
        except Exception:
            log.exception("MTProto session failed; bio lookups will be unavailable.")
    else:
        log.warning("Fresh API_HASH/STRING_SESSION required; bio lookups are disabled until configured.")

    # Restore pending automatic unmute timers after a process restart.
    now = int(datetime.now(timezone.utc).timestamp())
    for item in list(data.get("scheduled_unmutes", [])):
        remaining = int(item.get("unmute_at", now)) - now
        if remaining <= 0:
            try:
                await restore_chat_permissions(app.bot, int(item["chat_id"]), int(item["user_id"]))
                await clear_scheduled_unmute(int(item["chat_id"]), int(item["user_id"]))
            except TelegramError as exc:
                log.warning("Could not restore expired unmute: %s", exc)
        elif app.job_queue:
            app.job_queue.run_once(
                auto_unmute_job, remaining,
                data={"chat_id": int(item["chat_id"]), "user_id": int(item["user_id"])},
                name=f"unmute:{item['chat_id']}:{item['user_id']}",
            )


async def post_shutdown(app: Application):
    client = app.bot_data.get("mtproto")
    if client:
        await client.disconnect()


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.error("Unhandled update error: %s", context.error, exc_info=context.error)


def main():
    if not BOT_TOKEN or BOT_TOKEN.startswith("PASTE_"):
        raise RuntimeError("Set a NEW BotFather token in BOT_TOKEN at the top of main.py.")
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).post_shutdown(post_shutdown).build()

    # Private / common commands
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("setwelcomevideo", set_welcome_video))
    app.add_handler(CommandHandler("setsticker", set_sticker))
    app.add_handler(CommandHandler("addfsub", add_fsub))
    app.add_handler(CommandHandler("removefsub", remove_fsub))
    app.add_handler(CommandHandler("fsublist", fsub_list))
    app.add_handler(CommandHandler("whitelist", whitelist))
    app.add_handler(CommandHandler("protection", protection))
    app.add_handler(CommandHandler("broadcast", broadcast))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("subscribe", subscribe))
    app.add_handler(CommandHandler("unsubscribe", unsubscribe))

    # Group admin commands
    app.add_handler(CommandHandler("antilink", antilink))
    app.add_handler(CommandHandler("antibiolink", antibio))
    app.add_handler(CommandHandler("setwarn", setwarn))
    app.add_handler(CommandHandler("setaction", setaction))
    app.add_handler(CommandHandler("setmuteduration", setmuteduration))
    app.add_handler(CommandHandler("setwarndel", setwarndel))
    app.add_handler(CommandHandler("approve", approve))
    app.add_handler(CommandHandler("unapprove", unapprove))
    app.add_handler(CommandHandler("approvelist", approvelist))
    app.add_handler(CommandHandler("unwarn", unwarn))
    app.add_handler(CommandHandler("unmute", unmute))
    app.add_handler(CommandHandler("config", config_cmd))
    app.add_handler(CommandHandler("broadcastoptin", broadcast_optin))
    app.add_handler(CommandHandler("tagall", tagall_cmd))
    app.add_handler(CommandHandler("utag", utag_cmd))
    app.add_handler(CommandHandler("atag", atag_cmd))
    app.add_handler(CommandHandler("tagdelay", tagdelay_cmd))
    app.add_handler(CommandHandler("canceltags", canceltags_cmd))
    app.add_handler(CommandHandler("autocaptcha", autocaptcha_cmd))
    app.add_handler(CommandHandler("autoapprove", autoapprove_cmd))
    app.add_handler(CommandHandler("channelautoapprove", channelautoapprove_cmd))

    app.add_handler(ChatJoinRequestHandler(handle_join_request))
    app.add_handler(CallbackQueryHandler(check_join, pattern=r"^check_join$"))
    app.add_handler(CallbackQueryHandler(force_join_request_sent, pattern=r"^fsub_sent:"))
    app.add_handler(CallbackQueryHandler(begin_join_captcha, pattern=r"^verify_join:"))
    app.add_handler(CallbackQueryHandler(captcha_answer, pattern=r"^captcha:"))
    app.add_handler(CallbackQueryHandler(panel_callback, pattern=r"^panel:"))
    app.add_handler(CallbackQueryHandler(broadcast_callback, pattern=r"^broadcast:"))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, handle_new_members))
    app.add_handler(MessageHandler(filters.ChatType.CHANNEL, track_channel))
    app.add_handler(ChatMemberHandler(track_channel, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(register_chat_on_bot_add, ChatMemberHandler.MY_CHAT_MEMBER))
    app.add_handler(ChatMemberHandler(track_member_update, ChatMemberHandler.CHAT_MEMBER))
    app.add_handler(MessageHandler(filters.ChatType.PRIVATE & ~filters.COMMAND, panel_input))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & ~filters.COMMAND, moderate_group_message))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS & filters.COMMAND, track_group))

    app.add_error_handler(error_handler)
    log.info("BIO GUARD starting…")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
