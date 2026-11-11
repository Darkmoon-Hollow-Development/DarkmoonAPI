"""Per-guild full embed config for welcome and leave messages.

Stored as JSON in guild_config under WELCOME_KEY / LEAVE_KEY.
Each field is independently editable via /config welcome-set / leave-set.
"""

import json
import logging
from typing import Optional

import discord

from .helpers import EMBER_ORANGE, render_template

log = logging.getLogger("emberbot.embed_config")

WELCOME_KEY = "welcome_embed"
LEAVE_KEY = "leave_embed"
HONEYPOT_KEY = "honeypot_embed"
KICK_KEY = "kick_embed"
BAN_KEY = "ban_embed"
UNBAN_KEY = "unban_embed"

FIELDS = [
    "author_name",
    "author_icon",
    "author_url",
    "title",
    "title_url",
    "description",
    "thumbnail",
    "image",
    "footer_text",
    "footer_icon",
    "color",
]


async def load(db, guild_id: int, key: str) -> dict:
    raw = await db.get_config(guild_id, key)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        log.warning("Corrupt embed JSON in guild_config[%s][%s]", guild_id, key)
        return {}


async def save(db, guild_id: int, key: str, config: dict) -> None:
    await db.set_config(guild_id, key, json.dumps(config))


async def set_field(db, guild_id: int, key: str, field: str, value: str) -> None:
    if field not in FIELDS:
        raise ValueError(f"Unknown field: {field}")
    cfg = await load(db, guild_id, key)
    # convert literal "\n" sequences to real newlines (slash command convenience)
    cleaned = value.replace("\\n", "\n")
    cfg[field] = cleaned
    await save(db, guild_id, key, cfg)


async def clear_field(db, guild_id: int, key: str, field: str) -> None:
    cfg = await load(db, guild_id, key)
    cfg.pop(field, None)
    await save(db, guild_id, key, cfg)


async def reset(db, guild_id: int, key: str) -> None:
    await db.set_config(guild_id, key, None)


def _parse_color(value: Optional[str]) -> int:
    if not value:
        return EMBER_ORANGE
    v = value.strip().lstrip("#")
    try:
        return int(v, 16)
    except ValueError:
        return EMBER_ORANGE


def build_embed(
    config: dict,
    member: discord.abc.User,
    guild: Optional[discord.Guild] = None,
) -> Optional[discord.Embed]:
    """Render an embed from the config using user (Member or User) context.

    Returns None if config is empty. Pass `guild` when `member` is a plain User
    (e.g. fetched via bot.fetch_user) so `{server}` placeholders still resolve.
    """
    if not config:
        return None

    def r(key: str) -> str:
        return render_template(config.get(key) or "", member, guild=guild)

    embed = discord.Embed(color=_parse_color(config.get("color")))

    desc = r("description")
    if desc:
        embed.description = desc

    title = r("title")
    if title:
        embed.title = title
        title_url = r("title_url")
        if title_url:
            embed.url = title_url

    author_name = r("author_name")
    if author_name:
        author_kwargs = {"name": author_name}
        author_icon = r("author_icon")
        if author_icon:
            author_kwargs["icon_url"] = author_icon
        author_url = r("author_url")
        if author_url:
            author_kwargs["url"] = author_url
        embed.set_author(**author_kwargs)

    thumb = r("thumbnail")
    if thumb:
        embed.set_thumbnail(url=thumb)

    image = r("image")
    if image:
        embed.set_image(url=image)

    footer_text = r("footer_text")
    if footer_text:
        footer_kwargs = {"text": footer_text}
        footer_icon = r("footer_icon")
        if footer_icon:
            footer_kwargs["icon_url"] = footer_icon
        embed.set_footer(**footer_kwargs)

    return embed
