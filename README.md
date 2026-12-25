# BIO GUARD

Telegram group protection bot using `python-telegram-bot` and optional Telethon bio lookup.

## Configuration

Open `main.py` and set these values in the BOT CONFIG section:

- `BOT_TOKEN`: a newly generated BotFather token
- `MONGO_URL`: MongoDB Atlas connection string (paste it directly below `BOT_TOKEN`)
- `API_ID`, `API_HASH`, `STRING_SESSION`: a fresh, authorized Telethon user session for best-effort bio lookup

All configuration is inside `main.py`. The bot also accepts `MONGO_URL` or `MONGODB_URI` as Render environment variables; an environment value takes precedence over the in-file placeholder.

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


## Join-request CAPTCHA verification (new)

- Add BIO GUARD as an administrator in the target group and grant **Invite Users / Manage Join Requests**.
- Enable join requests on the group's invite link. Telegram supplies a temporary `user_chat_id` in the join-request update. BIO GUARD uses it to DM the requester directly; the user does **not** need to press `/start` first when this permission is available.
- Telegram's temporary contact permission is time-limited (normally 5 minutes), so BIO GUARD attempts the DM immediately. It never treats the ordinary `user.id` as permission to initiate a private chat.
- The DM reuses the configured welcome sticker/video, then shows **I AM NOT A ROBOT**. The user solves the maths CAPTCHA, and BIO GUARD approves the original join request.
- If Telegram does not provide `user_chat_id`, or the DM is rejected, BIO GUARD posts a private-start deep link in the group as a fallback. The user then opens it and presses `/start`.
- Keep the bot online and ensure it has join-request management permission. Existing welcome sticker/video and other group features remain configured as before.

### Force Join behavior

- Public force-join targets are checked through `getChatMember`; already-joined targets are hidden from the user's list.
- For private force-join targets, the user opens the invite link and taps **I SENT REQUEST**. Telegram does not expose a dependable pending-request membership state through `getChatMember`, so this confirmation is user-reported and the bot does not wait for the private target's approval. The original protected-group request can then proceed to CAPTCHA verification.
- The bot must be an administrator in force-join targets for reliable public membership checks.

The existing config variable names and values are retained. New runtime state is added to `bioguard_data.json` without deleting old keys.


## Added systems

### MongoDB TagAll
Paste your MongoDB Atlas connection string into `MONGO_URL` directly below `BOT_TOKEN` in `main.py` (or set `MONGO_URL` / `MONGODB_URI` in Render environment variables). The bot stores active members when it receives member-status updates, when users join while the bot is present, and when users send messages. Telegram Bot API does not expose a complete historical member list, so pre-existing silent members cannot be automatically imported.

TagAll mentions are sent in batches of up to 15 users per message to reduce message spam and avoid Telegram's message-length limit. Set `/tagdelay 2` to control the pause between batches.

- `/tagall MESSAGE` — saved active members
- `/utag MESSAGE` — active non-admins
- `/atag MESSAGE` — active admins
- `/tagdelay 2` — per-group delay (1–30 seconds)
- `/canceltags` — cancel current group task

The bot must be an administrator and receive member updates. Tagging sends one mention per message and may still be limited by Telegram flood controls.

### Join-request controls
- `/autocaptcha on|off` controls CAPTCHA for this chat.
- `/autoapprove on|off` controls automatic approval. CAPTCHA is on by default and must be turned off before auto-approval can be enabled.
- The bot needs permission to manage join requests. The success message shows JOIN GROUP when an invite link or public username is available.

For channels, a channel admin can use `/channelautoapprove on|off` inside the channel, or `/channelautoapprove CHANNEL_ID on|off` in the bot private chat. The bot must be an administrator with Invite Users / Manage Join Requests permission in that channel.
