import logging
from typing import Optional

import discord

from . import config_store, embed_config

log = logging.getLogger("emberbot.welcome")


async def _resolve_channel(bot, channel_id: int) -> Optional[discord.abc.Messageable]:
    channel = bot.get_channel(channel_id)
    if channel is not None:
        return channel
    try:
        return await bot.fetch_channel(channel_id)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        return None


async def _send(bot, member: discord.Member, key: str, *, ping_user: bool) -> None:
    if member.bot:
        return
    channel_id = await config_store.get_welcome_channel(bot.db, member.guild.id)
    if not channel_id:
        return
    cfg = await embed_config.load(bot.db, member.guild.id, key)
    embed = embed_config.build_embed(cfg, member)
    if embed is None:
        return
    channel = await _resolve_channel(bot, channel_id)
    if channel is None:
        return
    allowed = (
        discord.AllowedMentions(users=[member], everyone=False, roles=False)
        if ping_user
        else discord.AllowedMentions.none()
    )
    try:
        await channel.send(embed=embed, allowed_mentions=allowed)
    except Exception:
        log.exception("Failed to send %s embed for %s", key, member.id)


async def send(bot, member: discord.Member) -> None:
    await _send(bot, member, embed_config.WELCOME_KEY, ping_user=True)


async def send_leave(bot, member: discord.Member) -> None:
    await _send(bot, member, embed_config.LEAVE_KEY, ping_user=False)


def register(bot) -> None:
    # Hooked from logging_events.on_member_join and on_member_remove.
    pass
