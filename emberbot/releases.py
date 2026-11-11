"""Release announcement system.

Posts a single rich embed to the release channel when a mod is published.

Trigger sources:
- HTTP webhook at POST /webhook/release (HMAC-signed), called by the publish
  CI workflow once all platform jars have been pushed to Modrinth + CurseForge.
  See ci/github/publish.yml for a ready-made GitHub Actions workflow.
- /release-test admin slash command, for verifying the embed format.

One announcement per release: all loader/MC-version pairs are combined into a
single message with the appropriate mod role ping.
"""

import asyncio
import hashlib
import hmac
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import aiohttp
import discord
from aiohttp import web
from discord import app_commands

log = logging.getLogger("emberbot.releases")


# ---------------------------------------------------------------------------
# Per-mod registry. The "mod" key in the webhook payload looks up this table.
# ---------------------------------------------------------------------------


@dataclass
class ModEntry:
    key: str
    name: str
    role_id: int
    forgejo_repo: str
    modrinth_slug: Optional[str] = None
    curseforge_slug: Optional[str] = None
    color: int = 0xFF6A1F


MOD_REGISTRY: dict[str, ModEntry] = {
    "eclipsegate": ModEntry(
        key="eclipsegate",
        name="Eclipse gate",
        role_id=1555603027090608321,
        forgejo_repo="YourName/ExampleMod",
        modrinth_slug="eclipse-gate",
        curseforge_slug="eclipse-gate",
    ),
}


# ---------------------------------------------------------------------------
# Configuration via environment
# ---------------------------------------------------------------------------

RELEASE_CHANNEL_ID = int(os.environ.get("RELEASE_CHANNEL_ID") or 0) or None
RELEASE_WEBHOOK_SECRET = os.environ.get("RELEASE_WEBHOOK_SECRET") or None
RELEASE_WEBHOOK_HOST = os.environ.get("RELEASE_WEBHOOK_HOST") or "0.0.0.0"
RELEASE_WEBHOOK_PORT = int(os.environ.get("RELEASE_WEBHOOK_PORT") or 8080)
FORGEJO_BASE_URL = (
    os.environ.get("FORGEJO_BASE_URL") or "https://github.com"
).rstrip("/")
MODRINTH_API_KEY = os.environ.get("MODRINTH_API_KEY") or None


# ---------------------------------------------------------------------------
# Sample payload used by /release-test
# ---------------------------------------------------------------------------

SAMPLE_CHANGELOG = (
    "### Added\n"
    "- A new config option for the example feature.\n"
    "\n### Changed\n"
    "- Reworked how the example feature loads its data.\n"
    "\n### Fixed\n"
    "- Crash when the example feature ran on a dedicated server.\n"
)

SAMPLE_PLATFORMS = [
    "Forge 1.20.1",
    "Fabric 1.20.1",
    "NeoForge 1.21.1",
    "Fabric 1.21.1",
    "NeoForge 26.1",
    "Fabric 26.1",
]


# ---------------------------------------------------------------------------
# Modrinth/CurseForge stat fetchers
# ---------------------------------------------------------------------------


async def _fetch_modrinth(session: aiohttp.ClientSession, slug: str) -> Optional[dict]:
    headers = {"Accept": "application/json", "User-Agent": "EmberBot/1.0 (Discord)"}
    if MODRINTH_API_KEY:
        headers["Authorization"] = MODRINTH_API_KEY
    try:
        async with session.get(
            f"https://api.modrinth.com/v2/project/{slug}",
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=6),
        ) as resp:
            if resp.status == 404:
                return None
            resp.raise_for_status()
            return await resp.json()
    except Exception:
        log.exception("Modrinth fetch failed for %s", slug)
        return None


async def _fetch_curseforge(
    session: aiohttp.ClientSession, slug: str
) -> Optional[dict]:
    api_key = os.environ.get("CURSEFORGE_API_KEY")
    author_id = os.environ.get("CURSEFORGE_AUTHOR_ID")
    if not api_key or not author_id:
        return None
    params = {
        "gameId": 432,
        "authorId": author_id,
        "slug": slug,
        "pageSize": 1,
    }
    headers = {"x-api-key": api_key, "Accept": "application/json"}
    try:
        async with session.get(
            "https://api.curseforge.com/v1/mods/search",
            params=params,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=6),
        ) as resp:
            resp.raise_for_status()
            data = await resp.json()
    except Exception:
        log.exception("CurseForge fetch failed for %s", slug)
        return None
    hits = data.get("data", [])
    return hits[0] if hits else None


# ---------------------------------------------------------------------------
# Embed builder
# ---------------------------------------------------------------------------


def _normalize_platforms(raw: list) -> list[str]:
    """Accept either ['Forge 1.20.1', ...] or [{'loader': 'forge', 'mc_version': '1.20.1'}, ...]."""
    out = []
    for item in raw or []:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            loader = (item.get("loader") or "").strip()
            mc = (item.get("mc_version") or item.get("mc") or "").strip()
            if loader and mc:
                out.append(f"{loader.capitalize()} {mc}")
            elif loader or mc:
                out.append(loader or mc)
    return out


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def changelog_url(source_url: str) -> str:
    """Link to CHANGELOG.md on the repo's default branch.

    GitHub uses /blob/HEAD/; Forgejo and Gitea use /src/branch/<branch>/.
    """
    source_url = source_url.rstrip("/")
    if "github.com" in source_url.lower():
        return f"{source_url}/blob/HEAD/CHANGELOG.md"
    return f"{source_url}/src/branch/master/CHANGELOG.md"


def _clean_source_url(raw) -> Optional[str]:
    """Accept a repo URL from the webhook payload only if it looks like one."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip().rstrip("/")
    if not raw.startswith("https://") or any(c in raw for c in " <>\"()"):
        return None
    return raw


def _changelog_for_embed(changelog: str, source_url: Optional[str]) -> str:
    """Truncate to fit Discord's 4096-char description limit, leaving room for a tail link."""
    if not changelog:
        return ""
    body = changelog.strip()
    tail = (
        f"\n\n[Full changelog]({changelog_url(source_url)})"
        if source_url
        else ""
    )
    budget = 4096 - len(tail)
    if len(body) > budget:
        body = _truncate(body, budget)
    return body + tail


async def build_release_embed(
    session: aiohttp.ClientSession,
    mod: ModEntry,
    version: str,
    tag: str,
    changelog: str,
    platforms: list[str],
    source_url: Optional[str] = None,
) -> tuple[discord.Embed, discord.ui.View]:
    mr_data = (
        await _fetch_modrinth(session, mod.modrinth_slug) if mod.modrinth_slug else None
    )
    cf_data = (
        await _fetch_curseforge(session, mod.curseforge_slug)
        if mod.curseforge_slug
        else None
    )

    # The publish workflow sends its own repo URL; fall back to the registry.
    source_url = source_url or f"{FORGEJO_BASE_URL}/{mod.forgejo_repo}"
    release_url = f"{source_url}/releases/tag/{tag}"

    embed = discord.Embed(
        color=mod.color,
        title=f"🔥 {mod.name} {version}",
        url=release_url,
        timestamp=datetime.now(timezone.utc),
    )

    icon_url = (mr_data or {}).get("icon_url") if mr_data else None
    if icon_url:
        embed.set_author(name=f"{mod.name} • new release", icon_url=icon_url)
        embed.set_thumbnail(url=icon_url)
    else:
        embed.set_author(name=f"{mod.name} • new release")

    desc = _changelog_for_embed(changelog, source_url)
    if desc:
        embed.description = desc

    platforms = _normalize_platforms(platforms)
    if platforms:
        embed.add_field(
            name=f"Platforms ({len(platforms)})",
            value="\n".join(f"• `{p}`" for p in platforms),
            inline=True,
        )

    stat_lines = []
    mr_dl = (mr_data or {}).get("downloads")
    cf_dl = (cf_data or {}).get("downloadCount")
    total = (mr_dl or 0) + (cf_dl or 0)
    if total:
        stat_lines.append(f"**{total:,}** total")
    if mr_dl is not None:
        stat_lines.append(f"Modrinth: `{mr_dl:,}`")
    if cf_dl is not None:
        stat_lines.append(f"CurseForge: `{cf_dl:,}`")
    mr_followers = (mr_data or {}).get("followers")
    if mr_followers:
        stat_lines.append(f"Followers: `{mr_followers:,}`")
    if stat_lines:
        embed.add_field(name="Stats", value="\n".join(stat_lines), inline=True)

    embed.set_footer(text=f"v{version.lstrip('v')}")

    view = discord.ui.View()
    view.add_item(
        discord.ui.Button(
            label="Source",
            url=release_url,
            style=discord.ButtonStyle.link,
        )
    )
    if mod.modrinth_slug:
        view.add_item(
            discord.ui.Button(
                label="Modrinth",
                url=f"https://modrinth.com/mod/{mod.modrinth_slug}/versions",
                style=discord.ButtonStyle.link,
            )
        )
    if mod.curseforge_slug:
        view.add_item(
            discord.ui.Button(
                label="CurseForge",
                url=f"https://www.curseforge.com/minecraft/mc-mods/{mod.curseforge_slug}/files",
                style=discord.ButtonStyle.link,
            )
        )

    return embed, view


# ---------------------------------------------------------------------------
# Posting
# ---------------------------------------------------------------------------


async def post_release(
    bot,
    mod: ModEntry,
    version: str,
    tag: Optional[str],
    changelog: str,
    platforms: list,
    channel_id: Optional[int] = None,
    ping: bool = True,
    source_url: Optional[str] = None,
) -> discord.Message:
    target_channel_id = channel_id or RELEASE_CHANNEL_ID
    if not target_channel_id:
        raise RuntimeError("RELEASE_CHANNEL_ID is not configured")
    channel = bot.get_channel(target_channel_id)
    if channel is None:
        channel = await bot.fetch_channel(target_channel_id)

    tag = tag or f"v{version.lstrip('v')}"
    embed, view = await build_release_embed(
        bot.http_session,
        mod,
        version,
        tag,
        changelog,
        platforms,
        source_url=source_url,
    )

    content = f"<@&{mod.role_id}>" if ping else None
    allowed = (
        discord.AllowedMentions(roles=[discord.Object(id=mod.role_id)])
        if ping
        else discord.AllowedMentions.none()
    )
    return await channel.send(
        content=content,
        embed=embed,
        view=view,
        allowed_mentions=allowed,
    )


# ---------------------------------------------------------------------------
# HTTP webhook receiver
# ---------------------------------------------------------------------------


def _verify_signature(secret: str, body: bytes, header: Optional[str]) -> bool:
    if not header:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    provided = header.strip()
    if provided.startswith("sha256="):
        provided = provided[len("sha256=") :]
    return hmac.compare_digest(expected, provided)


def _make_webhook_handler(bot):
    async def handler(request: web.Request) -> web.Response:
        body = await request.read()
        if RELEASE_WEBHOOK_SECRET:
            sig = request.headers.get("X-Webhook-Signature")
            if not _verify_signature(RELEASE_WEBHOOK_SECRET, body, sig):
                log.warning("Rejecting release webhook: bad signature")
                return web.json_response({"error": "bad signature"}, status=401)
        try:
            payload = await request.json()
        except Exception:
            return web.json_response({"error": "invalid json"}, status=400)

        mod_key = (payload.get("mod") or "").strip().lower()
        version = (payload.get("version") or "").strip()
        tag = (payload.get("tag") or "").strip() or None
        changelog = payload.get("changelog") or ""
        platforms = payload.get("platforms") or []
        ping = bool(payload.get("ping", True))
        source_url = _clean_source_url(payload.get("source_url"))

        mod = MOD_REGISTRY.get(mod_key)
        if not mod:
            return web.json_response(
                {
                    "error": f"unknown mod: {mod_key}",
                    "known": list(MOD_REGISTRY.keys()),
                },
                status=404,
            )
        if not version:
            return web.json_response({"error": "version is required"}, status=400)

        try:
            msg = await post_release(
                bot,
                mod,
                version,
                tag,
                changelog,
                platforms,
                ping=ping,
                source_url=source_url,
            )
        except Exception as exc:
            log.exception("Failed to post release for %s %s", mod_key, version)
            return web.json_response({"error": str(exc)}, status=500)

        return web.json_response(
            {
                "posted": True,
                "message_id": str(msg.id),
                "message_url": msg.jump_url,
            }
        )

    return handler


async def _health(_: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def start_webhook_server(bot) -> None:
    app = web.Application()
    app.router.add_post("/webhook/release", _make_webhook_handler(bot))
    app.router.add_get("/healthz", _health)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, RELEASE_WEBHOOK_HOST, RELEASE_WEBHOOK_PORT)
    await site.start()
    log.info(
        "Release webhook listening on http://%s:%d/webhook/release (auth=%s)",
        RELEASE_WEBHOOK_HOST,
        RELEASE_WEBHOOK_PORT,
        "hmac" if RELEASE_WEBHOOK_SECRET else "none",
    )
    bot._release_webhook_runner = runner


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------


def register(bot) -> None:

    mod_choices = [
        app_commands.Choice(name=entry.name, value=entry.key)
        for entry in MOD_REGISTRY.values()
    ]

    @bot.tree.command(
        name="release-test",
        description="Post a test release announcement to verify the embed format.",
    )
    @app_commands.describe(
        mod="Which mod's release template to render",
        version="Version string to display (default 1.0.0)",
        dry_run="If true (default) the embed is shown only to you. False = post to the release channel.",
        ping="If False the role is not pinged when posting for real (ignored in dry-run).",
    )
    @app_commands.choices(mod=mod_choices)
    @app_commands.default_permissions(administrator=True)
    async def release_test(
        interaction: discord.Interaction,
        mod: app_commands.Choice[str],
        version: Optional[str] = None,
        dry_run: bool = True,
        ping: bool = False,
    ) -> None:
        entry = MOD_REGISTRY[mod.value]
        ver = (version or "1.0.0").strip()
        tag = f"v{ver.lstrip('v')}"

        await interaction.response.defer(ephemeral=True, thinking=True)

        try:
            embed, view = await build_release_embed(
                bot.http_session,
                entry,
                ver,
                tag,
                SAMPLE_CHANGELOG,
                SAMPLE_PLATFORMS,
            )
        except Exception as exc:
            log.exception("release-test build failed")
            await interaction.followup.send(f"Build failed: `{exc}`", ephemeral=True)
            return

        if dry_run:
            await interaction.followup.send(
                content=f"**Dry-run preview** (would ping <@&{entry.role_id}> in <#{RELEASE_CHANNEL_ID}>)",
                embed=embed,
                view=view,
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if not RELEASE_CHANNEL_ID:
            await interaction.followup.send(
                "RELEASE_CHANNEL_ID is not configured.",
                ephemeral=True,
            )
            return

        try:
            msg = await post_release(
                bot,
                entry,
                ver,
                tag,
                SAMPLE_CHANGELOG,
                SAMPLE_PLATFORMS,
                ping=ping,
            )
        except Exception as exc:
            log.exception("release-test post failed")
            await interaction.followup.send(f"Post failed: `{exc}`", ephemeral=True)
            return

        await interaction.followup.send(
            f"Posted test announcement: [jump]({msg.jump_url})",
            ephemeral=True,
        )

    # Start the HTTP webhook listener alongside the discord client.
    # register() is called from EmberBot.setup_hook(), which already runs on
    # the event loop, so create_task is safe.
    async def _start():
        try:
            await start_webhook_server(bot)
        except Exception:
            log.exception("Failed to start release webhook server")

    asyncio.get_event_loop().create_task(_start())
