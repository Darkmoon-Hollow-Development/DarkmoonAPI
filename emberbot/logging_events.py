import asyncio
import logging
from datetime import timedelta
from typing import Optional

import discord

from . import config_store, embed_config, welcome
from .helpers import ember_embed, find_audit_entry, format_duration, truncate

log = logging.getLogger("emberbot.logging")


async def _send_to_log(bot, guild_id: int, kind: str, **send_kwargs) -> None:
    chan_id = await config_store.get_log_channel(bot.db, guild_id, kind)
    if not chan_id:
        return
    channel = bot.get_channel(chan_id)
    if channel is None:
        try:
            channel = await bot.fetch_channel(chan_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
    try:
        await channel.send(**send_kwargs)
    except Exception:
        log.exception("Failed to post to %s log channel %s", kind, chan_id)


async def post_mod_log(
    bot,
    guild: discord.Guild,
    *,
    action: str,
    moderator: discord.abc.User,
    target: Optional[discord.abc.User] = None,
    reason: Optional[str] = None,
    extra_fields: Optional[list[tuple[str, str]]] = None,
) -> None:
    embed = ember_embed(title=f"Mod Action: {action}")
    if target:
        embed.add_field(
            name="Target",
            value=f"{target.mention} (`{target.id}`)",
            inline=True,
        )
    embed.add_field(
        name="Moderator",
        value=f"{moderator.mention} (`{moderator.id}`)",
        inline=True,
    )
    if reason:
        embed.add_field(name="Reason", value=truncate(reason, 1024), inline=False)
    if extra_fields:
        for name, value in extra_fields:
            embed.add_field(name=name, value=value[:1024], inline=False)
    embed.timestamp = discord.utils.utcnow()
    await _send_to_log(bot, guild.id, "mod", embed=embed)


def _account_age_field(member: discord.abc.User) -> tuple[str, bool]:
    age = discord.utils.utcnow() - member.created_at
    days = age.days
    if days >= 1:
        text = f"{days} day{'s' if days != 1 else ''}"
    else:
        hours = age.seconds // 3600
        text = f"{hours} hour{'s' if hours != 1 else ''}"
    return text, days < 7


_LABEL_TO_EMBED_KEY = {
    "Kicked": embed_config.KICK_KEY,
    "Banned": embed_config.BAN_KEY,
    "Unbanned": embed_config.UNBAN_KEY,
}


async def send_action_embed(
    bot,
    user: discord.abc.User,
    label: str,
    guild: Optional[discord.Guild] = None,
) -> None:
    """Post a kick/ban/unban embed in the welcome channel.

    Works for both Member (kick/ban from on_member_remove) and plain User
    (unban via fetch_user). Pass `guild` explicitly when `user` is a User.
    """
    g = guild or getattr(user, "guild", None)
    if g is None:
        return
    key = _LABEL_TO_EMBED_KEY.get(label)
    if not key:
        return
    channel_id = await config_store.get_welcome_channel(bot.db, g.id)
    if not channel_id:
        return
    cfg = await embed_config.load(bot.db, g.id, key)
    embed = embed_config.build_embed(cfg, user, guild=g)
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
        log.exception("Failed to post %s embed for %s", label, user.id)


# Back-compat alias used inside on_member_remove
async def _send_action_embed(bot, member: discord.Member, label: str) -> None:
    await send_action_embed(bot, member, label, guild=member.guild)


def _human_delta(delta: timedelta) -> str:
    secs = int(delta.total_seconds())
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m"
    if secs < 86400:
        return f"{secs // 3600}h {(secs % 3600) // 60}m"
    days = secs // 86400
    hours = (secs % 86400) // 3600
    if days < 30:
        return f"{days}d {hours}h"
    months = days // 30
    rem_days = days % 30
    if months < 12:
        return f"{months}mo {rem_days}d"
    years = months // 12
    rem_months = months % 12
    return f"{years}y {rem_months}mo"


def register(bot) -> None:
    async def on_message_edit(before: discord.Message, after: discord.Message) -> None:
        if not before.guild or before.author.bot:
            return
        if before.content == after.content:
            return
        embed = ember_embed(title="Message Edited")
        embed.add_field(
            name="Author",
            value=f"{before.author.mention} (`{before.author.id}`)",
            inline=True,
        )
        embed.add_field(name="Channel", value=before.channel.mention, inline=True)
        embed.add_field(name="Before", value=truncate(before.content), inline=False)
        embed.add_field(name="After", value=truncate(after.content), inline=False)
        embed.add_field(name="Jump", value=f"[Go to message]({after.jump_url})", inline=False)
        embed.set_footer(text=f"Message ID: {before.id}")
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, before.guild.id, "message", embed=embed)

    async def on_message(message: discord.Message) -> None:
        if message.author.bot or not message.guild:
            return
        try:
            await bot.db.bump_user_message_count(message.guild.id, message.author.id)
        except Exception:
            log.exception("Failed to bump message count for %s", message.author.id)

    async def on_message_delete(message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        # Give the audit log a moment to register a moderator delete.
        await asyncio.sleep(1.0)
        deleter = None
        try:
            entry = await find_audit_entry(
                message.guild,
                discord.AuditLogAction.message_delete,
                message.author.id,
                within_secs=15,
            )
            if entry:
                deleter = entry.user
        except Exception:
            log.exception("Audit lookup failed for delete")

        embed = ember_embed(title="Message Deleted")
        embed.add_field(
            name="Author",
            value=f"{message.author.mention} (`{message.author.id}`)",
            inline=True,
        )
        embed.add_field(name="Channel", value=message.channel.mention, inline=True)
        if deleter and deleter.id != message.author.id:
            embed.add_field(
                name="Deleted By",
                value=f"{deleter.mention} (`{deleter.id}`)",
                inline=True,
            )
        else:
            embed.add_field(name="Deleted By", value="Author (self-delete)", inline=True)
        embed.add_field(name="Content", value=truncate(message.content), inline=False)
        if message.attachments:
            embed.add_field(
                name="Attachments",
                value=str(len(message.attachments)),
                inline=True,
            )
        embed.set_footer(text=f"Message ID: {message.id}")
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, message.guild.id, "message", embed=embed)

    async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent) -> None:
        if payload.cached_message is not None:
            return  # handled by on_message_delete
        if payload.guild_id is None:
            return
        embed = ember_embed(title="Message Deleted (uncached)")
        embed.add_field(name="Channel", value=f"<#{payload.channel_id}>", inline=True)
        embed.set_footer(text=f"Message ID: {payload.message_id}")
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, payload.guild_id, "message", embed=embed)

    async def on_bulk_message_delete(messages: list[discord.Message]) -> None:
        if not messages or not messages[0].guild:
            return
        await asyncio.sleep(1.0)
        guild = messages[0].guild
        channel = messages[0].channel
        embed = ember_embed(title=f"{len(messages)} messages purged")
        embed.add_field(name="Channel", value=channel.mention, inline=True)
        try:
            entry = await find_audit_entry(
                guild,
                discord.AuditLogAction.message_bulk_delete,
                channel.id,
                within_secs=15,
            )
            if entry and entry.user:
                embed.add_field(
                    name="By",
                    value=f"{entry.user.mention} (`{entry.user.id}`)",
                    inline=True,
                )
        except Exception:
            log.exception("Audit lookup failed for bulk delete")
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, guild.id, "message", embed=embed)

    async def on_member_join(member: discord.Member) -> None:
        from . import raid  # local import to avoid circular dep
        kick_reason = await raid.evaluate_join(bot, member)
        if kick_reason:
            await raid.kick_for_raid(bot, member, kick_reason)
            return
        await welcome.send(bot, member)
        age_text, is_new = _account_age_field(member)
        embed = ember_embed(title="Member Joined")
        embed.add_field(
            name="User",
            value=f"{member.mention} ({member.name}) `{member.id}`",
            inline=False,
        )
        embed.add_field(
            name="Account Created",
            value=f"<t:{int(member.created_at.timestamp())}:f> (<t:{int(member.created_at.timestamp())}:R>)",
            inline=False,
        )
        embed.add_field(name="Account Age", value=age_text, inline=True)
        embed.add_field(name="Member Count", value=str(member.guild.member_count or 0), inline=True)
        if is_new:
            embed.add_field(name="Flag", value="New account (under 7 days)", inline=True)
        try:
            stats = await bot.db.get_user_stats(member.guild.id, member.id)
        except Exception:
            stats = None
            log.exception("Stats lookup failed on join")
        if stats and stats[0]:
            embed.add_field(
                name="Returning Member",
                value=f"Sent {stats[0]} message(s) previously. Last seen <t:{stats[2]}:R>",
                inline=False,
            )
        try:
            warn_count = await bot.db.warning_count(member.guild.id, member.id)
            if warn_count:
                embed.add_field(name="Active Warnings", value=str(warn_count), inline=True)
        except Exception:
            pass
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, member.guild.id, "member", embed=embed)

    async def on_member_remove(member: discord.Member) -> None:
        await asyncio.sleep(1.5)
        guild = member.guild
        label = "Left"
        reason = None
        moderator = None
        ban_entry = await find_audit_entry(guild, discord.AuditLogAction.ban, member.id, within_secs=10)
        if ban_entry:
            label = "Banned"
            reason = ban_entry.reason
            moderator = ban_entry.user
        else:
            kick_entry = await find_audit_entry(guild, discord.AuditLogAction.kick, member.id, within_secs=10)
            if kick_entry:
                label = "Kicked"
                reason = kick_entry.reason
                moderator = kick_entry.user
        if label == "Left":
            await welcome.send_leave(bot, member)
        elif label in ("Kicked", "Banned"):
            # Skip the kick/ban announcement when the honeypot was responsible:
            # the honeypot module already posted its own "Caught a bot!" embed.
            if (reason or "").strip() != "Hacked Account/Bot":
                await _send_action_embed(bot, member, label)
        embed = ember_embed(title=f"Member {label}")
        embed.add_field(
            name="User",
            value=f"{member.mention} ({member.name}) `{member.id}`",
            inline=False,
        )
        # Account age
        age_text, _ = _account_age_field(member)
        embed.add_field(name="Account Age", value=age_text, inline=True)
        # Time in server (since last join)
        if member.joined_at:
            in_server = discord.utils.utcnow() - member.joined_at
            embed.add_field(
                name="Time in Server",
                value=f"{_human_delta(in_server)} (joined <t:{int(member.joined_at.timestamp())}:R>)",
                inline=True,
            )
        # Messages sent
        try:
            stats = await bot.db.get_user_stats(guild.id, member.id)
        except Exception:
            stats = None
            log.exception("Stats lookup failed on leave")
        msg_count = stats[0] if stats else 0
        embed.add_field(name="Messages Sent", value=str(msg_count), inline=True)
        # Roles
        roles = [r for r in member.roles if r.name != "@everyone"]
        if roles:
            value = ", ".join(r.mention for r in roles[:20])
            if len(roles) > 20:
                value += f" (+{len(roles) - 20} more)"
            embed.add_field(name=f"Roles ({len(roles)})", value=value, inline=False)
        # Warning history
        try:
            warn_count = await bot.db.warning_count(guild.id, member.id)
            if warn_count:
                embed.add_field(name="Active Warnings", value=str(warn_count), inline=True)
        except Exception:
            pass
        # Member count
        embed.add_field(name="Member Count After", value=str(guild.member_count or 0), inline=True)
        # Kick/ban specifics
        if moderator:
            embed.add_field(
                name="Moderator",
                value=f"{moderator.mention} (`{moderator.id}`)",
                inline=False,
            )
        if reason:
            embed.add_field(name="Reason", value=truncate(reason, 1024), inline=False)
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, guild.id, "member", embed=embed)

    async def on_member_ban(guild: discord.Guild, user: discord.User) -> None:
        # Audit-log enrichment handled in on_member_remove for cached members.
        # For users banned without prior join (rare), still log it here.
        embed = ember_embed(title="User Banned (event)")
        embed.add_field(name="User", value=f"<@{user.id}> (`{user.id}`)", inline=True)
        embed.timestamp = discord.utils.utcnow()
        # Light log only; richer entry comes from on_member_remove if applicable.
        await _send_to_log(bot, guild.id, "member", embed=embed)

    async def on_member_unban(guild: discord.Guild, user: discord.User) -> None:
        embed = ember_embed(title="User Unbanned")
        embed.add_field(name="User", value=f"<@{user.id}> (`{user.id}`)", inline=True)
        unban_entry = await find_audit_entry(guild, discord.AuditLogAction.unban, user.id, within_secs=10)
        if unban_entry and unban_entry.user:
            embed.add_field(
                name="Moderator",
                value=f"{unban_entry.user.mention} (`{unban_entry.user.id}`)",
                inline=True,
            )
        embed.timestamp = discord.utils.utcnow()
        await _send_to_log(bot, guild.id, "member", embed=embed)

    async def on_member_update(before: discord.Member, after: discord.Member) -> None:
        guild = after.guild
        if before.roles != after.roles:
            added = [r for r in after.roles if r not in before.roles]
            removed = [r for r in before.roles if r not in after.roles]
            if added or removed:
                embed = ember_embed(title="Roles Updated")
                embed.add_field(name="User", value=f"{after.mention} (`{after.id}`)", inline=False)
                if added:
                    embed.add_field(
                        name="Added",
                        value=", ".join(r.mention for r in added),
                        inline=False,
                    )
                if removed:
                    embed.add_field(
                        name="Removed",
                        value=", ".join(r.mention for r in removed),
                        inline=False,
                    )
                embed.timestamp = discord.utils.utcnow()
                await _send_to_log(bot, guild.id, "member", embed=embed)
        if before.nick != after.nick:
            embed = ember_embed(title="Nickname Changed")
            embed.add_field(name="User", value=f"{after.mention} (`{after.id}`)", inline=False)
            embed.add_field(name="Before", value=before.nick or "(none)", inline=True)
            embed.add_field(name="After", value=after.nick or "(none)", inline=True)
            embed.timestamp = discord.utils.utcnow()
            await _send_to_log(bot, guild.id, "member", embed=embed)
        if (before.timed_out_until is None) != (after.timed_out_until is None):
            if after.timed_out_until is not None:
                remaining = after.timed_out_until - discord.utils.utcnow()
                secs = max(0, int(remaining.total_seconds()))
                embed = ember_embed(title="Member Timed Out (event)")
                embed.add_field(name="User", value=f"{after.mention} (`{after.id}`)", inline=False)
                embed.add_field(name="Until", value=f"<t:{int(after.timed_out_until.timestamp())}:R>", inline=True)
                embed.add_field(name="Duration", value=format_duration(secs), inline=True)
                embed.timestamp = discord.utils.utcnow()
                await _send_to_log(bot, guild.id, "member", embed=embed)

    bot.add_listener(on_message, "on_message")
    bot.add_listener(on_message_edit, "on_message_edit")
    bot.add_listener(on_message_delete, "on_message_delete")
    bot.add_listener(on_raw_message_delete, "on_raw_message_delete")
    bot.add_listener(on_bulk_message_delete, "on_bulk_message_delete")
    bot.add_listener(on_member_join, "on_member_join")
    bot.add_listener(on_member_remove, "on_member_remove")
    bot.add_listener(on_member_ban, "on_member_ban")
    bot.add_listener(on_member_unban, "on_member_unban")
    bot.add_listener(on_member_update, "on_member_update")
