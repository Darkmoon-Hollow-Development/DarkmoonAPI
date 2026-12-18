import logging
import os
import time
from typing import Callable, Optional

import aiohttp
import discord
from dotenv import load_dotenv
from discord import app_commands

from emberbot import (
    autorole,
    config_cmds,
    cringe_filter,
    db as embot_db,
    embed_cmd,
    honeypot,
    info,
    logging_events,
    mclogs,
    moderation,
    mute,
    notes,
    raid,
    reactionroles,
    releases,
    snipe,
    support_autoreply,
    support_close,
    tags,
    welcome,
    youtube_clean,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("emberbot")

# Load settings from .env next to this file (Docker's env_file still takes priority).
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = os.environ.get("DISCORD_GUILD_ID") or None
RULES_CHANNEL_ID = os.environ.get("RULES_CHANNEL_ID") or None
POST_GUIDELINES_URL = os.environ.get("POST_GUIDELINES_URL") or None
FAQ_CHANNEL_ID = os.environ.get("FAQ_CHANNEL_ID") or None
SUPPORT_CHANNEL_ID = os.environ.get("SUPPORT_CHANNEL_ID") or None

UNSUPPORTED_MODS = ["Example Old Mod"]
CURSEFORGE_API_KEY = os.environ.get("CURSEFORGE_API_KEY") or None
CURSEFORGE_AUTHOR_ID = os.environ.get("CURSEFORGE_AUTHOR_ID") or None
MODRINTH_API_KEY = os.environ.get("MODRINTH_API_KEY") or None
DOCS_BASE_URL = (os.environ.get("DOCS_BASE_URL") or "").rstrip("/") or None

MODLOADER_NAMES = {1: "Forge", 2: "Cauldron", 3: "LiteLoader", 4: "Fabric", 5: "Quilt", 6: "NeoForge"}

GUILD = discord.Object(id=int(GUILD_ID)) if GUILD_ID else None
EMBER_ORANGE = 0xFF6A1F

START_TIME = time.monotonic()


class EmberBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.http_session: Optional[aiohttp.ClientSession] = None
        self.db: Optional[embot_db.Database] = None
        self._extra_listeners: dict[str, list[Callable]] = {}

    def add_listener(self, coro: Callable, name: str) -> None:
        """Register an extra async listener for a Discord event.

        Stacks multiple listeners on the same event (which raw discord.Client
        cannot do via the @event decorator). The base dispatch still runs.
        """
        self._extra_listeners.setdefault(name, []).append(coro)

    def dispatch(self, event_name: str, *args, **kwargs) -> None:
        super().dispatch(event_name, *args, **kwargs)
        listeners = self._extra_listeners.get("on_" + event_name)
        if not listeners:
            return
        for listener in listeners:
            self.loop.create_task(
                self._run_listener(listener, event_name, *args, **kwargs)
            )

    async def _run_listener(self, listener: Callable, event_name: str, *args, **kwargs) -> None:
        try:
            await listener(*args, **kwargs)
        except Exception:
            log.exception("Listener for %s raised", event_name)

    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()

        db_path = os.environ.get("EMBERBOT_DB_PATH", "/data/emberbot.sqlite3")
        self.db = await embot_db.init(db_path)
        if GUILD:
            await self.db.seed_defaults_if_empty(int(GUILD_ID))

        moderation.register(self)
        mute.register(self)
        logging_events.register(self)
        welcome.register(self)
        reactionroles.register(self)
        tags.register(self)
        config_cmds.register(self)
        cringe_filter.register(self)
        honeypot.register(self)
        info.register(self)
        notes.register(self)
        snipe.register(self)
        embed_cmd.register(self)
        raid.register(self)
        autorole.register(self)
        releases.register(self)
        youtube_clean.register(self)
        support_autoreply.register(self)
        support_close.register(self)
        mclogs.register(self)

        if GUILD:
            self.tree.copy_global_to(guild=GUILD)
            synced = await self.tree.sync(guild=GUILD)
            log.info("Synced %d commands to guild %s", len(synced), GUILD_ID)
        else:
            synced = await self.tree.sync()
            log.info("Synced %d global commands (may take up to 1h)", len(synced))

    async def close(self) -> None:
        runner = getattr(self, "_release_webhook_runner", None)
        if runner is not None:
            try:
                await runner.cleanup()
            except Exception:
                log.exception("Release webhook cleanup failed")
        if self.http_session:
            await self.http_session.close()
        if self.db:
            try:
                await self.db.conn.close()
            except Exception:
                log.exception("DB close failed")
        await super().close()


bot = EmberBot()


@bot.event
async def on_ready() -> None:
    log.info("Logged in as %s (id=%s)", bot.user, bot.user.id if bot.user else "?")


def _format_uptime(seconds: int) -> str:
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    if m or h or d:
        parts.append(f"{m}m")
    parts.append(f"{s}s")
    return " ".join(parts)


@bot.tree.command(description="Health check. Replies with pong, uptime, and latency.")
async def ping(interaction: discord.Interaction) -> None:
    uptime = _format_uptime(int(time.monotonic() - START_TIME))
    latency_ms = round(bot.latency * 1000)
    embed = discord.Embed(
        title=":ping_pong: Pong!",
        color=EMBER_ORANGE,
    )
    embed.add_field(name="Uptime", value=f"`{uptime}`", inline=True)
    embed.add_field(name="Latency", value=f"`{latency_ms} ms`", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)


async def _send_rules_warning(interaction: discord.Interaction, user: discord.Member) -> None:
    if RULES_CHANNEL_ID:
        description = (
            f"You are not following the server rules. Review them in <#{RULES_CHANNEL_ID}>.\n\n"
            "Continued violations will result in being muted, kicked, or banned."
        )
    else:
        description = (
            "You are not following the server rules. Review them now.\n\n"
            "Continued violations will result in being muted, kicked, or banned."
        )
    embed = discord.Embed(
        title=":warning: Rules Warning",
        description=description,
        color=EMBER_ORANGE,
    )
    embed.set_footer(text=f"Issued by {interaction.user.display_name}")
    await interaction.response.send_message(
        content=user.mention,
        embed=embed,
        allowed_mentions=discord.AllowedMentions(users=[user]),
    )


@bot.tree.command(description="Warn a user (or thread OP) to follow the server rules.")
@app_commands.describe(user="Who to warn. Defaults to the OP when run inside a thread.")
@app_commands.default_permissions(manage_messages=True)
async def rules(interaction: discord.Interaction, user: Optional[discord.Member] = None) -> None:
    if user is None:
        user = await _resolve_thread_op(interaction)
    if user is None:
        await interaction.response.send_message(
            ":warning: No user specified. Type `/rules @user`, or right-click their name or message and use **Apps > Rules Warning**.",
            ephemeral=True,
        )
        return
    await _send_rules_warning(interaction, user)


@bot.tree.context_menu(name="Rules Warning")
@app_commands.default_permissions(manage_messages=True)
async def rules_message_menu(interaction: discord.Interaction, message: discord.Message) -> None:
    author = message.author
    if not isinstance(author, discord.Member):
        if interaction.guild:
            try:
                author = await interaction.guild.fetch_member(author.id)
            except (discord.NotFound, discord.HTTPException):
                author = None
    if author is None:
        await interaction.response.send_message(
            ":warning: That message's author isn't a current member of this server.",
            ephemeral=True,
        )
        return
    await _send_rules_warning(interaction, author)


@bot.tree.context_menu(name="Rules Warning")
@app_commands.default_permissions(manage_messages=True)
async def rules_user_menu(interaction: discord.Interaction, member: discord.Member) -> None:
    await _send_rules_warning(interaction, member)


POST_GUIDELINES_BODY = (
    "## 🛠️ Help / Bug Reports\n"
    "- **Logs (required):** Attach your log file (the bot uploads it for you) or paste an https://mclo.gs link. **No crash screenshots.**\n"
    "- **What happened (required):** Short description.\n"
    "- **How to reproduce (required):** Steps to trigger it.\n"
    "- **Visuals (optional):** Screenshot or short video.\n"
    "- **GitHub issue (optional):** Create one if you can and link it.\n\n"
    "## 💡 Feedback / Suggestions\n"
    "- **Idea:** Ideas for changes or new things.\n"
    "- **Reason:** Why it's a good idea.\n"
    "- **Example:** One example of how it could be implemented.\n\n"
    "**ALWAYS INCLUDE A MOD TAG IF APPLICABLE.**"
)


async def _resolve_thread_op(interaction: discord.Interaction) -> Optional[discord.Member]:
    channel = interaction.channel
    if not isinstance(channel, discord.Thread):
        return None
    owner_id = channel.owner_id
    if not owner_id or not interaction.guild:
        return channel.owner if isinstance(channel.owner, discord.Member) else None
    if isinstance(channel.owner, discord.Member):
        return channel.owner
    try:
        return await interaction.guild.fetch_member(owner_id)
    except (discord.NotFound, discord.HTTPException):
        return None


async def _send_post_rules_warning(interaction: discord.Interaction, user: discord.Member) -> None:
    if POST_GUIDELINES_URL:
        intro = (
            f"Your post does not follow the [post guidelines]({POST_GUIDELINES_URL}). "
            "Posts that don't follow them will be ignored, deleted, or asked to provide further info."
        )
    else:
        intro = (
            "Your post does not follow the post guidelines. "
            "Posts that don't follow them will be ignored, deleted, or asked to provide further info."
        )
    embed = discord.Embed(
        title=":warning: Post Guidelines Warning",
        description=f"{intro}\n\n{POST_GUIDELINES_BODY}",
        color=EMBER_ORANGE,
    )
    embed.set_footer(text=f"Issued by {interaction.user.display_name}")
    await interaction.response.send_message(
        content=user.mention,
        embed=embed,
        allowed_mentions=discord.AllowedMentions(users=[user]),
    )


@bot.tree.command(name="post-rules", description="Warn a user (or thread OP) that their post breaks the guidelines.")
@app_commands.describe(user="Who to warn. Defaults to the OP when run inside a forum post or thread.")
@app_commands.default_permissions(manage_messages=True)
async def post_rules(interaction: discord.Interaction, user: Optional[discord.Member] = None) -> None:
    if user is None:
        user = await _resolve_thread_op(interaction)
    if user is None:
        await interaction.response.send_message(
            ":warning: No user specified. Type `/post-rules @user`, or right-click their name or message and use **Apps > Post Rules Warning**, or run this inside a forum post to target its OP.",
            ephemeral=True,
        )
        return
    await _send_post_rules_warning(interaction, user)


@bot.tree.context_menu(name="Post Rules Warning")
@app_commands.default_permissions(manage_messages=True)
async def post_rules_message_menu(interaction: discord.Interaction, message: discord.Message) -> None:
    author = message.author
    if not isinstance(author, discord.Member):
        if interaction.guild:
            try:
                author = await interaction.guild.fetch_member(author.id)
            except (discord.NotFound, discord.HTTPException):
                author = None
    if author is None:
        await interaction.response.send_message(
            ":warning: That message's author isn't a current member of this server.",
            ephemeral=True,
        )
        return
    await _send_post_rules_warning(interaction, author)


@bot.tree.context_menu(name="Post Rules Warning")
@app_commands.default_permissions(manage_messages=True)
async def post_rules_user_menu(interaction: discord.Interaction, member: discord.Member) -> None:
    await _send_post_rules_warning(interaction, member)


@bot.tree.command(description="Point a user to the FAQ channel.")
@app_commands.describe(user="Optional: who to direct to the FAQ")
async def faq(interaction: discord.Interaction, user: Optional[discord.Member] = None) -> None:
    if FAQ_CHANNEL_ID:
        description = f"Check out <#{FAQ_CHANNEL_ID}> for answers to common questions."
    else:
        description = "Check the FAQ channel for answers to common questions."
    embed = discord.Embed(
        title="Frequently Asked Questions",
        description=description,
        color=EMBER_ORANGE,
    )
    content = user.mention if user else None
    allowed = discord.AllowedMentions(users=[user]) if user else discord.AllowedMentions.none()
    await interaction.response.send_message(
        content=content,
        embed=embed,
        allowed_mentions=allowed,
    )


@bot.tree.command(description="Show how to get support and which mods are no longer supported.")
@app_commands.describe(user="Optional: who to direct to support")
async def support(interaction: discord.Interaction, user: Optional[discord.Member] = None) -> None:
    if SUPPORT_CHANNEL_ID and POST_GUIDELINES_URL:
        description = (
            f"Open a post in <#{SUPPORT_CHANNEL_ID}> describing your issue. "
            f"Make sure to follow the [post guidelines]({POST_GUIDELINES_URL}) first."
        )
    elif SUPPORT_CHANNEL_ID:
        description = (
            f"Open a post in <#{SUPPORT_CHANNEL_ID}> describing your issue. "
            "Make sure to follow the post guidelines first."
        )
    else:
        description = (
            "Open a post in the support channel describing your issue. "
            "Make sure to follow the post guidelines first."
        )

    embed = discord.Embed(
        title="Getting Support",
        description=description,
        color=EMBER_ORANGE,
    )
    embed.add_field(
        name="Unsupported Mods",
        value=(
            "The following mods are **no longer maintained or supported**. "
            "Please do not ask for support for them:\n"
            + "\n".join(f"- **{m}**" for m in UNSUPPORTED_MODS)
        ),
        inline=False,
    )

    content = user.mention if user else None
    allowed = discord.AllowedMentions(users=[user]) if user else discord.AllowedMentions.none()
    await interaction.response.send_message(
        content=content,
        embed=embed,
        allowed_mentions=allowed,
    )


@bot.tree.command(description="Look up one of the configured author's mods on CurseForge.")
@app_commands.describe(name="Mod name (or partial name) to search for")
async def mod(interaction: discord.Interaction, name: str) -> None:
    if not CURSEFORGE_API_KEY or not CURSEFORGE_AUTHOR_ID:
        await interaction.response.send_message(
            ":warning: CurseForge lookup is not configured. Missing API key or author ID.",
            ephemeral=True,
        )
        return

    await interaction.response.defer()

    params = {
        "gameId": 432,
        "authorId": CURSEFORGE_AUTHOR_ID,
        "searchFilter": name,
        "sortField": 6,
        "sortOrder": "desc",
        "pageSize": 1,
    }
    headers = {"x-api-key": CURSEFORGE_API_KEY, "Accept": "application/json"}

    try:
        async with bot.http_session.get(
            "https://api.curseforge.com/v1/mods/search",
            params=params,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
    except Exception as e:
        log.exception("CurseForge request failed")
        await interaction.followup.send(
            f":warning: CurseForge request failed: `{e}`", ephemeral=True
        )
        return

    hits = data.get("data", [])
    if not hits:
        await interaction.followup.send(
            f":mag: No mod by you matches `{name}`.", ephemeral=True
        )
        return

    m = hits[0]
    slug = m.get("slug")
    cf_url = (m.get("links") or {}).get("websiteUrl")

    modrinth = await _fetch_modrinth_project(slug) if slug else None

    latest_files = m.get("latestFilesIndexes") or []
    latest_version = latest_files[0]["filename"] if latest_files else None
    loaders = sorted({
        MODLOADER_NAMES.get(f.get("modLoader"), str(f.get("modLoader")))
        for f in latest_files
        if f.get("modLoader") is not None
    })
    game_versions = []
    seen_gv = set()
    for f in latest_files:
        gv = f.get("gameVersion")
        if gv and gv not in seen_gv:
            seen_gv.add(gv)
            game_versions.append(gv)
        if len(game_versions) >= 6:
            break
    categories = [c.get("name") for c in (m.get("categories") or [])][:4]
    authors = [a.get("name") for a in (m.get("authors") or [])]

    cf_downloads = m.get("downloadCount", 0)
    mr_downloads = modrinth.get("downloads", 0) if modrinth else 0
    total_downloads = cf_downloads + mr_downloads

    embed = discord.Embed(
        title=m.get("name", "Unknown mod"),
        url=cf_url,
        description=m.get("summary") or "",
        color=EMBER_ORANGE,
    )

    downloads_value = f"**{total_downloads:,}** total\nCurseForge: `{cf_downloads:,}`"
    if modrinth:
        downloads_value += f"\nModrinth: `{mr_downloads:,}`"
    embed.add_field(name="Downloads", value=downloads_value, inline=False)

    if loaders:
        embed.add_field(name="Loaders", value=", ".join(loaders), inline=True)
    if game_versions:
        embed.add_field(
            name="Game Versions",
            value=", ".join(f"`{v}`" for v in game_versions),
            inline=True,
        )
    if categories:
        embed.add_field(name="Categories", value=", ".join(categories), inline=True)
    if latest_version:
        embed.add_field(name="Latest File", value=f"`{latest_version}`", inline=False)
    if authors:
        embed.set_footer(text=f"By {', '.join(authors)}")

    logo = (m.get("logo") or {}).get("thumbnailUrl")
    if logo:
        embed.set_thumbnail(url=logo)

    view = discord.ui.View()
    if cf_url:
        view.add_item(discord.ui.Button(
            label="CurseForge", url=cf_url, style=discord.ButtonStyle.link,
        ))
    if modrinth and modrinth.get("slug"):
        view.add_item(discord.ui.Button(
            label="Modrinth",
            url=f"https://modrinth.com/mod/{modrinth['slug']}",
            style=discord.ButtonStyle.link,
        ))
    if DOCS_BASE_URL and slug:
        view.add_item(discord.ui.Button(
            label="Docs",
            url=f"{DOCS_BASE_URL}/{slug}/",
            style=discord.ButtonStyle.link,
        ))
    if (m.get("links") or {}).get("sourceUrl"):
        view.add_item(discord.ui.Button(
            label="Source", url=m["links"]["sourceUrl"], style=discord.ButtonStyle.link,
        ))

    await interaction.followup.send(embed=embed, view=view)


async def _fetch_modrinth_project(slug: str) -> Optional[dict]:
    headers = {"Accept": "application/json", "User-Agent": "EmberBot/1.0 (Discord)"}
    if MODRINTH_API_KEY:
        headers["Authorization"] = MODRINTH_API_KEY
    try:
        async with bot.http_session.get(
            f"https://api.modrinth.com/v2/project/{slug}",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status == 404:
                return None
            resp.raise_for_status()
            return await resp.json()
    except Exception:
        log.exception("Modrinth lookup failed for slug=%s", slug)
        return None


if __name__ == "__main__":
    bot.run(TOKEN, log_handler=None)
