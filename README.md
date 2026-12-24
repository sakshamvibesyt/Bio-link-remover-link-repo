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

For force-join channels, add the bot as an administrator in every required channel. Then use `/addfsub CHAT_ID INVITE_URL`. Membership is checked on `/start` and again whenever the user taps **VERIFY MEMBERSHIP**. If a user leaves any required channel, the next `/start` check blocks access until they rejoin. Keep the bot as an administrator so membership checks can be performed reliably.

## Commands

- `/start`, `/help`, `/panel`
- Owner: `/setwelcomevideo`, `/setsticker`, `/addfsub`, `/removefsub`, `/fsublist`, `/protection`, `/whitelist`, `/broadcast`
- Group admins: `/antilink`, `/antibiolink`, `/setwarn`, `/setaction`, `/setmuteduration`, `/setwarndel`, `/approve`, `/unapprove`, `/approvelist`, `/unwarn`, `/unmute`, `/config`, `/broadcastoptin`
- Owner `/broadcast` targets every known private user, tracked group, and tracked channel. Users must have started the bot; the bot must be present in groups and be an administrator in channels to publish there. Telegram blocks delivery to users who blocked the bot, and inaccessible chats are reported as failed. `/subscribe` and `/broadcastoptin` remain available for compatibility but are not required for owner broadcasts.

## Broadcast coverage

The bot records private users after they start it, groups after it sees group activity, and channels when it receives a channel post or a bot-membership update. Telegram does not let a bot discover every group/channel it has ever been added to, so a channel must be connected to the bot and generate an update before it can be included in the broadcast target list.

## Bio lookup limitation

The Telegram Bot API does not provide member profile bios. BIO GUARD uses the configured Telethon session to attempt a profile lookup, preferring a public `@username` when available. The session does not automatically join groups, but private/non-resolvable profiles, missing access hashes, privacy restrictions, Telegram rate limits, or session failures can prevent lookup. In those cases the bot cannot reliably know that a bio contains a link. Link messages themselves are still checked by the Bot API message filters.

## Important credential safety

The credentials in the previous source were exposed. This package intentionally keeps the same configuration variable names but leaves compromised secrets as placeholders. Revoke the old bot token in BotFather and create a fresh token; generate a fresh Telethon session before enabling bio checks. Do not reuse the old token or session.


## Join-request DM verification

The bot handles group and channel join requests with a DM arithmetic check. It approves only after the requester answers correctly. The bot must be an administrator with **Invite Users / Manage Join Requests** permission. Telegram prevents bots from starting unsolicited private chats, so the requester must have opened the bot before; otherwise the request remains pending and the bot logs the DM failure. Verification records expire after the configured time.

## MongoDB member tracking

Set `MONGODB_URI` and `MONGODB_DATABASE` in `main.py` to enable MongoDB storage. Member records are keyed by group ID and user ID and updated on join/leave/admin-status updates. Only members observed after the bot is added can be tracked; Telegram Bot API does not provide a complete historical member-list export. A local JSON fallback is retained if MongoDB is not configured or temporarily unavailable.

## Tag commands

- `/tagall your message` — tag all saved members.
- `/Utag your message` (also `/utag`) — tag regular members only.
- `/atag your message` — tag administrators only.
- `/tagdelay 3` — set per-message delay in seconds (3–30).
- `/canceltags` — stop the active tag run.

Each tag is sent as a separate quoted message containing one user mention. Tag commands are restricted to group admins and use the group's saved member records. The bot must receive membership updates; enable the `chat_member` update type through polling (the included application requests all update types).

## Anti-link behavior

Message anti-link detection removes actual URL entities, domains, Telegram invite links and URL buttons. Plain `@username` mentions and Telegram user mentions are allowed.
