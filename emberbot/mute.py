"""Role-based mutes that persist across restarts and rejoins and expire on their own."""

import logging
import time
from typing import Optional

import discord
from discord import app_commands

from . import config_store, logging_events
from .helpers import ember_embed, format_duration, parse_duration, safe_dm
from .modrules import MUTE_DENY, can_moderate

log = logging.getLogger("emberbot.mute")

MUTE_ROLE_NAME = "Muted"


async def apply_overwrite(channel: discord.abc.GuildChannel, role: discord.Role) -> bool:
    overwrite = channel.overwrites_for(role)
    if all(getattr(overwrite, name) is False for name in MUTE_DENY):
        return True
    for name in MUTE_DENY:
        setattr(overwrite, name, False)
    try:
        await channel.set_permissions(role, overwrite=overwrite, reason="EmberBot mute role")
        return True
    except (discord.Forbidden, discord.HTTPException) as e:
        log.warning("Mute overwrite failed on channel %s: %s", channel.id, e)
        return False


async def apply_overwrites(guild: discord.Guild, role: discord.Role) -> int:
    applied = 0
    for channel in guild.channels:
        if await apply_overwrite(channel, role):
            applied += 1
    return applied


async def get_mute_role(bot, guild: discord.Guild) -> Optional[discord.Role]:
    role_id = await config_store.get_mute_role(bot.db, guild.id)
    return guild.get_role(role_id) if role_id else None


async def ensure_mute_role(bot, guild: discord.Guild) -> discord.Role:
    role = await get_mute_role(bot, guild)
    if role is not None:
        return role
    role = await guild.create_role(
        name=MUTE_ROLE_NAME,
        permissions=discord.Permissions.none(),
        reason="EmberBot mute role",
    )
    await config_store.set_mute_role(bot.db, guild.id, role.id)
    await apply_overwrites(guild, role)
    log.info("Created mute role %s in guild %s", role.id, guild.id)
    return role


async def expire_mutes(bot, now: int) -> None:
    for guild_id, user_id, reason, moderator_id in await bot.db.list_expired_mutes(now):
        guild = bot.get_guild(guild_id)
        if not guild:
            continue
        member = guild.get_member(user_id)
        role = await get_mute_role(bot, guild)
        if member is not None and role is not None and role in member.roles:
            try:
                await member.remove_roles(role, reason="Mute expired")
            except discord.Forbidden:
                log.warning("No permission to unmute %s in %s", user_id, guild_id)
                continue
            except discord.HTTPException as e:
                log.warning("Auto-unmute failed for %s: %s", user_id, e)
                continue
        await bot.db.remove_mute(guild_id, user_id)
        log.info("Auto-unmuted %s in %s (mute expired)", user_id, guild_id)
        if member is not None:
            await safe_dm(
                member,
                ember_embed(
                    title=f"Unmuted in {guild.name}",
                    description=(
                        "Your mute has expired. You can talk again.\n"
                        f"Original reason: {reason or '(none)'}"
                    ),
                ),
            )
        await bot.db.record_action(
            guild_id=guild_id,
            action="unmute_auto",
            moderator_id=bot.user.id if bot.user else 0,
            target_id=user_id,
            reason="Mute expired",
            metadata={"original_moderator_id": moderator_id},
        )
        try:
            await logging_events.post_mod_log(
                bot, guild,
                action="unmute (auto, mute expired)",
                moderator=bot.user,
                target=member,
                reason=f"Mute expired (original by <@{moderator_id}>)",
                extra_fields=None if member else [("Target ID", str(user_id))],
            )
        except Exception:
            log.exception("post_mod_log failed for auto-unmute")


def register(bot) -> None:

    @bot.tree.command(description="Mute a member with the mute role. Leave duration blank for permanent.")
    @app_commands.describe(
        user="Member to mute",
        duration="Duration (e.g. 10m, 1h, 1d, 2w). Leave blank for permanent.",
        reason="Reason",
    )
    @app_commands.default_permissions(moderate_members=True)
    async def mute(
        interaction: discord.Interaction,
        user: discord.Member,
        duration: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        refusal = can_moderate(interaction.user, user, guild.me)
        if refusal:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        secs: Optional[int] = None
        if duration:
            secs = parse_duration(duration)
            if not secs or secs < 60:
                await interaction.response.send_message(
                    "Could not parse duration, or it is under 1 minute. "
                    "Try `10m`, `1h`, `1d`, `2w`.",
                    ephemeral=True,
                )
                return
        await interaction.response.defer(ephemeral=True)
        try:
            role = await ensure_mute_role(bot, guild)
        except discord.Forbidden:
            await interaction.followup.send(
                "I need Manage Roles and Manage Channels to set up the mute role.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"Mute role setup failed: `{e}`", ephemeral=True)
            return
        try:
            await user.add_roles(role, reason=f"By {interaction.user}: {reason or 'no reason'}")
        except discord.Forbidden:
            await interaction.followup.send(
                "I don't have permission to give that member the mute role.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"Mute failed: `{e}`", ephemeral=True)
            return

        expires_at = int(time.time()) + secs if secs else None
        await bot.db.add_mute(guild.id, user.id, expires_at, reason, interaction.user.id)
        await bot.db.record_action(
            guild_id=guild.id,
            action="mute",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"duration_secs": secs, "expires_at": expires_at, "role_id": role.id},
        )
        duration_text = f"for {format_duration(secs)}" if secs else "permanently"
        await safe_dm(
            user,
            ember_embed(
                title=f"Muted in {guild.name}",
                description=(
                    f"You have been muted {duration_text}.\n"
                    f"Reason: {reason or '(none)'}"
                ),
            ),
        )
        extras = [("Duration", format_duration(secs))] if secs else [("Duration", "permanent")]
        if expires_at:
            extras.append(("Expires", f"<t:{expires_at}:R>"))
        await logging_events.post_mod_log(
            bot, guild, action="mute",
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=extras,
        )
        await interaction.followup.send(
            f"Muted {user.mention} {duration_text}.", ephemeral=True
        )

    @bot.tree.command(description="Remove a member's mute.")
    @app_commands.describe(user="Member to unmute", reason="Reason")
    @app_commands.default_permissions(moderate_members=True)
    async def unmute(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        role = await get_mute_role(bot, guild)
        has_role = role is not None and role in user.roles
        has_row = await bot.db.get_mute(guild.id, user.id) is not None
        if not has_role and not has_row:
            await interaction.response.send_message(
                f"{user.mention} is not muted.", ephemeral=True
            )
            return
        if has_role:
            try:
                await user.remove_roles(role, reason=f"By {interaction.user}: {reason or 'no reason'}")
            except discord.Forbidden:
                await interaction.response.send_message(
                    "I don't have permission to remove the mute role.", ephemeral=True
                )
                return
            except discord.HTTPException as e:
                await interaction.response.send_message(f"Unmute failed: `{e}`", ephemeral=True)
                return
        await bot.db.remove_mute(guild.id, user.id)
        await bot.db.record_action(
            guild_id=guild.id,
            action="unmute",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
        )
        await safe_dm(
            user,
            ember_embed(
                title=f"Unmuted in {guild.name}",
                description=f"Your mute has been removed. You can talk again.\nReason: {reason or '(none)'}",
            ),
        )
        await logging_events.post_mod_log(
            bot, guild, action="unmute",
            moderator=interaction.user, target=user, reason=reason,
        )
        await interaction.response.send_message(
            f"Unmuted {user.mention}.", ephemeral=True
        )

    async def on_member_join(member: discord.Member) -> None:
        row = await bot.db.get_mute(member.guild.id, member.id)
        if not row:
            return
        expires_at, reason, moderator_id = row
        if expires_at is not None and expires_at <= int(time.time()):
            return
        role = await get_mute_role(bot, member.guild)
        if role is None:
            log.warning("Mute role missing in guild %s, cannot re-mute %s", member.guild.id, member.id)
            return
        try:
            await member.add_roles(role, reason="Active mute re-applied on rejoin")
        except (discord.Forbidden, discord.HTTPException) as e:
            log.warning("Failed to re-mute %s on rejoin: %s", member.id, e)
            return
        await logging_events.post_mod_log(
            bot, member.guild,
            action="mute (re-applied on rejoin)",
            moderator=bot.user,
            target=member,
            reason=reason,
            extra_fields=[
                ("Original Moderator", f"<@{moderator_id}>"),
                ("Expires", f"<t:{expires_at}:R>" if expires_at else "permanent"),
            ],
        )

    async def on_guild_channel_create(channel: discord.abc.GuildChannel) -> None:
        role = await get_mute_role(bot, channel.guild)
        if role is not None:
            await apply_overwrite(channel, role)

    bot.add_listener(on_member_join, "on_member_join")
    bot.add_listener(on_guild_channel_create, "on_guild_channel_create")
