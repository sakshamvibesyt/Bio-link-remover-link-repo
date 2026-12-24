# BIO GUARD

Telegram group protection bot using `python-telegram-bot` and optional Telethon bio lookup.

## Configuration

Open `main.py` and set these values in the BOT CONFIG section:

- `BOT_TOKEN`: a newly generated BotFather token
- `API_ID`, `API_HASH`, `STRING_SESSION`: a fresh, authorized Telethon user session for best-effort bio lookup

All configuration is inside `main.py`; environment variables are not required.

## Bot permissions

Add the bot as an administrator in each protected group and grant:

- Delete messages
- Restrict members (for mute/unmute)
- Ban users (if the group uses kick/ban actions)

For force-join channels, add the bot as an administrator in every required channel. Then use `/addfsub CHAT_ID INVITE_URL`.

## Commands

- `/start`, `/help`, `/panel`
- Owner: `/setwelcomevideo`, `/setsticker`, `/addfsub`, `/removefsub`, `/fsublist`, `/protection`, `/whitelist`, `/broadcast`
- Group admins: `/antilink`, `/antibiolink`, `/setwarn`, `/setaction`, `/setmuteduration`, `/setwarndel`, `/approve`, `/unapprove`, `/approvelist`, `/unwarn`, `/unmute`, `/config`, `/broadcastoptin`
- Broadcast recipients must opt in with `/subscribe` in private chat or a group admin must enable `/broadcastoptin on` in that group.

## Bio lookup limitation

The Telegram Bot API does not provide member profile bios. BIO GUARD uses the configured Telethon session to attempt a profile lookup, preferring a public `@username` when available. The session does not automatically join groups, but private/non-resolvable profiles, missing access hashes, privacy restrictions, Telegram rate limits, or session failures can prevent lookup. In those cases the bot cannot reliably know that a bio contains a link. Link messages themselves are still checked by the Bot API message filters.

## Important credential safety

The credentials in the previous source were exposed. This package intentionally keeps the same configuration variable names but leaves compromised secrets as placeholders. Revoke the old bot token in BotFather and create a fresh token; generate a fresh Telethon session before enabling bio checks. Do not reuse the old token or session.
