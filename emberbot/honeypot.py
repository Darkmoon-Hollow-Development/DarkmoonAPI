"""Honeypot channel for catching hacked accounts and bots.

Anyone (except mods/admins) who posts in HONEYPOT_CHANNEL_ID is banned
with reason "Hacked Account/Bot". Background tasks rotate the channel
name and post short-lived bait messages so the channel looks like
active scam content that spam bots target. A pinned warning embed
tells real users not to post.
"""

import asyncio
import logging
import os
import random
from typing import Optional

import discord

log = logging.getLogger("emberbot.honeypot")

HONEYPOT_CHANNEL_ID = int(os.environ.get("HONEYPOT_CHANNEL_ID") or 0)

DECOY_NAMES = [
    "nitro-giveaway",
    "free-nitro",
    "claim-nitro",
    "nitro-drops",
    "steam-giveaway",
    "free-gift-cards",
    "free-skins",
    "discord-rewards",
    "staff-giveaway",
    "prize-claims",
    "claim-your-gift",
    "valorant-points-free",
    "free-skin-codes",
    "monthly-giveaway",
]

BAIT_MESSAGES = [
    "thanks for the gift!",
    "claimed, ty",
    "did anyone else get theirs?",
    "still working?",
    "first!",
    "got mine, thanks",
    "lol",
    "where do i claim",
    "is this real",
    "thx",
    "got it!",
    "anyone got an extra",
    "got mine 5 minutes ago, works",
    "thx fam",
    "lmao easy",
]

WARNING_MARKER = "EMBERBOT_HONEYPOT_WARNING_V1"

RENAME_MIN_SECS = 20 * 60
RENAME_MAX_SECS = 40 * 60
BAIT_MIN_SECS = 15 * 60
BAIT_MAX_SECS = 45 * 60
BAIT_DELETE_MIN_SECS = 2
BAIT_DELETE_MAX_SECS = 5


class HoneypotCounter(discord.ui.View):
    """A view holding one disabled button that shows the lifetime ban count."""

    def __init__(self, count: int) -> None:
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Button(
                label=f"Bots Caught: {count}",
                style=discord.ButtonStyle.danger,
                disabled=True,
            )
        )


async def _get_count(bot, guild_id: int) -> int:
    try:
        row = await bot.db.fetch_one(
            "SELECT COUNT(*) FROM mod_actions WHERE guild_id=? AND action=?",
            (guild_id, "ban_honeypot"),
        )
        return int(row[0]) if row else 0
    except Exception:
        log.exception("Failed to fetch honeypot count")
        return 0


async def _find_warning_message(bot, channel: discord.TextChannel) -> Optional[discord.Message]:
    try:
        pinned = await channel.pins()
    except (discord.Forbidden, discord.HTTPException):
        return None
    for msg in pinned:
        if not bot.user or msg.author.id != bot.user.id:
            continue
        if not msg.embeds:
            continue
        footer = msg.embeds[0].footer
        if footer and footer.text and WARNING_MARKER in footer.text:
            return msg
    return None


async def _update_counter(bot, guild_id: int) -> None:
    channel = bot.get_channel(HONEYPOT_CHANNEL_ID)
    if channel is None:
        return
    msg = await _find_warning_message(bot, channel)
    if msg is None:
        return
    count = await _get_count(bot, guild_id)
    try:
        await msg.edit(view=HoneypotCounter(count))
    except (discord.Forbidden, discord.HTTPException):
        log.exception("Failed to update honeypot counter")


def _build_warning() -> discord.Embed:
    embed = discord.Embed(
        title="DO NOT POST IN THIS CHANNEL",
        description=(
            "This channel is a **honeypot** for catching hacked accounts and bots.\n\n"
            "**Posting any message here will get you banned immediately.**\n\n"
            "The channel name and any messages you see are bait. Real users have "
            "no reason to type here. Move along."
        ),
        color=0xFF3030,
    )
    embed.set_footer(text=WARNING_MARKER)
    return embed


async def _ensure_warning(bot, channel: discord.TextChannel) -> None:
    existing = await _find_warning_message(bot, channel)
    count = await _get_count(bot, channel.guild.id)
    if existing is not None:
        try:
            await existing.edit(view=HoneypotCounter(count))
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to refresh counter on existing warning")
        return
    try:
        sent = await channel.send(embed=_build_warning(), view=HoneypotCounter(count))
        await sent.pin(reason="Honeypot warning")
        log.info("Posted and pinned honeypot warning in %s", channel.id)
    except (discord.Forbidden, discord.HTTPException):
        log.exception("Failed to post/pin honeypot warning")


async def _rename_loop(bot) -> None:
    await bot.wait_until_ready()
    await asyncio.sleep(60)  # first rename ~1 min after startup
    while not bot.is_closed():
        try:
            channel = bot.get_channel(HONEYPOT_CHANNEL_ID)
            if channel is not None:
                pool = [n for n in DECOY_NAMES if n != channel.name]
                if pool:
                    new_name = random.choice(pool)
                    try:
                        await channel.edit(name=new_name, reason="Honeypot rotation")
                        log.info("Renamed honeypot to %s", new_name)
                    except discord.Forbidden:
                        log.warning("No permission to rename honeypot")
                    except discord.HTTPException as e:
                        log.warning("Honeypot rename failed: %s", e)
        except Exception:
            log.exception("Rename loop error")
        await asyncio.sleep(random.randint(RENAME_MIN_SECS, RENAME_MAX_SECS))


async def _bait_loop(bot) -> None:
    await bot.wait_until_ready()
    await asyncio.sleep(45)  # first bait ~45s after startup
    while not bot.is_closed():
        try:
            channel = bot.get_channel(HONEYPOT_CHANNEL_ID)
            if channel is not None:
                content = random.choice(BAIT_MESSAGES)
                try:
                    msg = await channel.send(
                        content,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                    await asyncio.sleep(random.randint(BAIT_DELETE_MIN_SECS, BAIT_DELETE_MAX_SECS))
                    try:
                        await msg.delete()
                    except discord.HTTPException:
                        pass
                except discord.Forbidden:
                    log.warning("No permission to post honeypot bait")
                except discord.HTTPException as e:
                    log.warning("Bait post failed: %s", e)
        except Exception:
            log.exception("Bait loop error")
        await asyncio.sleep(random.randint(BAIT_MIN_SECS, BAIT_MAX_SECS))


async def _startup(bot) -> None:
    await bot.wait_until_ready()
    channel = bot.get_channel(HONEYPOT_CHANNEL_ID)
    if channel is None:
        try:
            channel = await bot.fetch_channel(HONEYPOT_CHANNEL_ID)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            log.warning("Cannot fetch honeypot channel %s", HONEYPOT_CHANNEL_ID)
            return
    if isinstance(channel, discord.TextChannel):
        await _ensure_warning(bot, channel)


def register(bot) -> None:
    if not HONEYPOT_CHANNEL_ID:
        log.info("HONEYPOT_CHANNEL_ID not set; honeypot disabled.")
        return

    from . import config_store, embed_config, logging_events

    async def _post_caught_message(member: discord.Member) -> None:
        channel_id = await config_store.get_welcome_channel(bot.db, member.guild.id)
        if not channel_id:
            return
        cfg = await embed_config.load(bot.db, member.guild.id, embed_config.HONEYPOT_KEY)
        embed = embed_config.build_embed(cfg, member)
        if embed is None:
            return
        channel = bot.get_channel(channel_id)
        if channel is None:
            try:
                channel = await bot.fetch_channel(channel_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        try:
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception:
            log.exception("Failed to post caught-a-bot embed")

    async def on_message_honeypot(message: discord.Message) -> None:
        if message.channel.id != HONEYPOT_CHANNEL_ID:
            return
        if bot.user and message.author.id == bot.user.id:
            return
        guild = message.guild
        if not guild:
            return
        # Exempt staff so they can test/inspect the channel safely.
        if isinstance(message.author, discord.Member):
            perms = message.author.guild_permissions
            if perms.administrator or perms.ban_members or perms.manage_guild:
                return
        target = message.author
        content_preview = (message.content or "")[:200] or "(no text)"
        try:
            await guild.ban(target, reason="Hacked Account/Bot", delete_message_days=1)
            log.info("Honeypot ban: %s (%s)", target, target.id)
        except discord.Forbidden:
            log.warning("No permission to ban %s in honeypot", target.id)
            return
        except discord.HTTPException as e:
            log.warning("Honeypot ban failed for %s: %s", target.id, e)
            return

        try:
            await bot.db.record_action(
                guild_id=guild.id,
                action="ban_honeypot",
                moderator_id=bot.user.id if bot.user else 0,
                target_id=target.id,
                reason="Hacked Account/Bot",
                metadata={
                    "channel_id": message.channel.id,
                    "content": content_preview,
                },
            )
        except Exception:
            log.exception("record_action failed for honeypot ban")

        try:
            await logging_events.post_mod_log(
                bot, guild,
                action="ban (honeypot)",
                moderator=bot.user,
                target=target,
                reason="Hacked Account/Bot",
                extra_fields=[
                    ("Honeypot Channel", message.channel.mention),
                    ("Message", content_preview),
                ],
            )
        except Exception:
            log.exception("post_mod_log failed for honeypot ban")

        await _update_counter(bot, guild.id)

        if isinstance(target, discord.Member):
            await _post_caught_message(target)

    bot.add_listener(on_message_honeypot, "on_message")
    bot.loop.create_task(_startup(bot))
    bot.loop.create_task(_rename_loop(bot))
    bot.loop.create_task(_bait_loop(bot))
    log.info("Honeypot registered for channel %s", HONEYPOT_CHANNEL_ID)
