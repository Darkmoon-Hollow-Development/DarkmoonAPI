# Discord bot

A moderation and support bot for a Minecraft mod community. Built on discord.py 2.4 with a SQLite database.

## What it does

- Moderation: warn, mute, kick, ban, softban, timed mutes, warn escalation, notes, voice moderation
- Logging of joins, leaves, edits, deletes and mod actions to a log channel
- Welcome and leave embeds, reaction roles, auto-role on join
- Raid mode, a honeypot channel that bans spam bots, and a blocked words filter
- Support forum helpers: auto-replies when a post is missing logs, `/close` and `/reopen`
- Uploads Minecraft log files to mclo.gs and replies with a short summary
- Tags (saved replies), `/embed`, `/snipe`, `/rules`, `/faq`, `/support`
- `/mod` looks up mods on CurseForge and Modrinth
- Release announcements through a webhook your CI can call

Every feature is optional. If its setting is blank, it turns itself off.

## Setup

1. Create an application at https://discord.com/developers/applications and add a bot.
2. On the Bot tab, turn on the Server Members and Message Content intents.
3. Invite the bot with the `bot` and `applications.commands` scopes. Administrator is easiest. Otherwise it needs to manage roles, channels, messages and members.
4. Copy `.env.example` to `.env` and fill in at least `DISCORD_TOKEN` and `DISCORD_GUILD_ID`.
5. The bot's role must sit above any role it should give out or moderate.

## Running

With Docker (recommended):

```
docker compose up -d --build
docker compose logs -f
```

The database is kept in `./data`. The container runs as user ID 1000, so if the bot can't write there, run `sudo chown 1000:1000 data`.

Without Docker, use Python 3.12:

```
pip install -r requirements.txt
set -a; . ./.env; set +a
EMBERBOT_DB_PATH=./data/bot.sqlite3 python bot.py
```

## Things to edit by hand

- `emberbot/releases.py`: `MOD_REGISTRY` holds one example entry. Add one per mod with its role to ping, repo and Modrinth/CurseForge slugs. Set `role_id=0` until you have a role.
- `bot.py`: `UNSUPPORTED_MODS` is the list shown by `/support`. `POST_GUIDELINES_BODY` is the text shown by `/post-rules`.
- `emberbot/cringe_words.txt`: blocked words, one per line. Restart the bot after editing.
- Embed color: search for `0xFF6A1F` and replace it with your own hex color.

Most other settings (log channels, welcome messages, escalation rules) are set in Discord with `/config`.

## Release webhook

The bot listens on port 8080 at `POST /webhook/release`. Send JSON like this:

```json
{
  "mod": "examplemod",
  "version": "1.2.0",
  "changelog": "### Fixed\n- A bug",
  "platforms": ["Fabric 1.21.1", "NeoForge 1.21.1"]
}
```

Optional fields: `tag` (defaults to `v<version>`), `ping` (defaults to `true`), and `source_url`, the repo's web address. When `source_url` is sent, the Source button and "Full changelog" link use it instead of `forgejo_repo` from `MOD_REGISTRY`. Changelog links work for both GitHub and Forgejo repos.

If `RELEASE_WEBHOOK_SECRET` is set, sign the body with HMAC-SHA256 using that secret and send the hex digest in the `X-Webhook-Signature` header (a `sha256=` prefix is fine). Use `/release-test` in Discord to preview the embed. If you don't use this, remove the `ports` lines from `docker-compose.yml`.

### Publishing from GitHub Actions

`ci/github/` has two workflows to copy into a **mod's** repo under `.github/workflows/` (not into this bot's repo):

- `build.yml` builds every loader on each push and pull request.
- `publish.yml` runs when you push a `v*` tag. It builds each loader, uploads the jars to Modrinth and CurseForge, creates a GitHub release with all the jars attached, and then calls this bot's webhook to post the announcement.

To set one up:

1. Fill in `MODRINTH_ID`, `CURSEFORGE_ID` and `CURSEFORGE_SLUG` at the top of `publish.yml`, and edit the matrix to match your loaders and Minecraft versions.
2. Make sure the mod's `gradle.properties` has `mod_id`, `mod_name` and `mod_version`, and that `mod_id` is a key in `MOD_REGISTRY`.
3. Add these repo secrets: `MODRINTH_TOKEN`, `CURSEFORGE_TOKEN`, `DISCORD_RELEASE_WEBHOOK_URL` (for example `https://bot.example.com/webhook/release`) and `DISCORD_RELEASE_WEBHOOK_SECRET` (same value as `RELEASE_WEBHOOK_SECRET`).
4. Release with `git tag v1.2.0 && git push origin v1.2.0`.

GitHub's runners call the bot over the internet, so the webhook port has to be reachable from outside, and `RELEASE_WEBHOOK_SECRET` must be set. Putting it behind a reverse proxy with HTTPS is best. The workflow pulls the release notes from the `## v1.2.0`, `## 1.2.0` or `## [1.2.0]` section of `CHANGELOG.md`. Run it from the Actions tab to test the builds without uploading anything.

## Tests

```
python3 tests/test_mclogs.py
```

Each file in `tests/` runs on its own and doesn't need discord.py installed.
