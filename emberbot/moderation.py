import asyncio
import logging
import time
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands

from . import logging_events, mute
from .helpers import ember_embed, format_duration, parse_duration, safe_dm, truncate
from .modrules import can_moderate

log = logging.getLogger("emberbot.moderation")

MAX_TIMEOUT_SECS = 28 * 86400


async def _refuse_unrankable(interaction: discord.Interaction, user: discord.Member) -> bool:
    refusal = can_moderate(interaction.user, user, interaction.guild.me)
    if refusal:
        await interaction.response.send_message(refusal, ephemeral=True)
        return True
    return False


async def _expiry_loop(bot) -> None:
    """Every 60s: lift expired temp bans and mutes, DM and log."""
    await bot.wait_until_ready()
    while not bot.is_closed():
        now = int(time.time())
        try:
            await _expire_temp_bans(bot, now)
        except Exception:
            log.exception("Temp ban expiry error")
        try:
            await mute.expire_mutes(bot, now)
        except Exception:
            log.exception("Mute expiry error")
        await asyncio.sleep(60)


async def _expire_temp_bans(bot, now: int) -> None:
    expired = await bot.db.list_expired_temp_bans(now)
    for guild_id, user_id, reason, moderator_id in expired:
        guild = bot.get_guild(guild_id)
        if not guild:
            continue
        obj = discord.Object(id=user_id)
        try:
            await guild.unban(obj, reason="Temp ban expired")
            log.info("Auto-unbanned %s in %s (temp expired)", user_id, guild_id)
        except discord.NotFound:
            pass  # already unbanned manually
        except discord.Forbidden:
            log.warning("No permission to auto-unban %s", user_id)
            continue
        except discord.HTTPException as e:
            log.warning("Auto-unban failed for %s: %s", user_id, e)
            continue
        await bot.db.remove_temp_ban(guild_id, user_id)
        # DM the user (often fails since the user no longer shares the server)
        target = None
        try:
            target = await bot.fetch_user(user_id)
            await safe_dm(
                target,
                ember_embed(
                    title=f"Unbanned from {guild.name}",
                    description=(
                        "Your temporary ban has expired.\n"
                        f"Original reason: {reason or '(none)'}\n"
                        "You may rejoin if you have an invite."
                    ),
                ),
            )
        except (discord.NotFound, discord.HTTPException):
            pass
        # Public unban announcement in welcome channel (visible even if DM failed)
        if target is not None:
            try:
                await logging_events.send_action_embed(
                    bot, target, "Unbanned", guild=guild
                )
            except Exception:
                log.exception("welcome unban embed failed for %s", user_id)
        await bot.db.record_action(
            guild_id=guild_id,
            action="unban_auto",
            moderator_id=bot.user.id if bot.user else 0,
            target_id=user_id,
            reason="Temp ban expired",
            metadata={"original_moderator_id": moderator_id},
        )
        try:
            await logging_events.post_mod_log(
                bot, guild,
                action="unban (auto, temp expired)",
                moderator=bot.user,
                target=None,
                reason=f"Temp ban expired (original by <@{moderator_id}>)",
                extra_fields=[("Target ID", str(user_id))],
            )
        except Exception:
            log.exception("post_mod_log failed for auto-unban")


async def _apply_escalation(
    bot,
    guild: discord.Guild,
    member: discord.Member,
    moderator: discord.abc.User,
    new_count: int,
) -> Optional[str]:
    rule = await bot.db.get_escalation(guild.id, new_count)
    if not rule:
        return None
    action, dur = rule
    reason = f"Auto-escalation: reached {new_count} active warnings"

    # DM the user BEFORE the action so kick/ban messages arrive while they
    # can still see them.
    if action == "timeout":
        secs = min(int(dur or 0), MAX_TIMEOUT_SECS)
        dm_title = f"Timed out in {guild.name}"
        dm_body = (
            f"You have been timed out for {format_duration(secs)} because you "
            f"reached {new_count} active warning(s)."
        )
    elif action == "kick":
        dm_title = f"Kicked from {guild.name}"
        dm_body = (
            f"You have been kicked because you reached {new_count} active "
            "warning(s). You can rejoin if your invite still works."
        )
    elif action == "ban":
        dm_title = f"Banned from {guild.name}"
        dm_body = (
            f"You have been banned because you reached {new_count} active "
            "warning(s)."
        )
    else:
        dm_title = dm_body = None

    if dm_title:
        try:
            dm_embed = ember_embed(title=dm_title, description=dm_body)
            await member.send(embed=dm_embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

    try:
        if action == "timeout":
            secs = min(int(dur or 0), MAX_TIMEOUT_SECS)
            until = discord.utils.utcnow() + timedelta(seconds=secs)
            await member.timeout(until, reason=reason)
        elif action == "kick":
            await guild.kick(member, reason=reason)
        elif action == "ban":
            await guild.ban(member, reason=reason, delete_message_days=0)
        else:
            return None
    except discord.Forbidden:
        log.warning("Lacking permission to %s %s during escalation", action, member.id)
        return None
    except discord.HTTPException:
        log.exception("Escalation HTTP error")
        return None
    await bot.db.record_action(
        guild_id=guild.id,
        action="auto_escalate",
        moderator_id=moderator.id,
        target_id=member.id,
        reason=reason,
        metadata={"applied": action, "duration_secs": dur, "warn_count": new_count},
    )
    return f"{action}" + (f" ({format_duration(int(dur))})" if dur else "")


def register(bot) -> None:
    bot.loop.create_task(_expiry_loop(bot))

    @bot.tree.command(description="Warn a user.")
    @app_commands.describe(user="Member to warn", reason="Reason for the warning")
    @app_commands.default_permissions(manage_messages=True)
    async def warn(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if user.bot:
            await interaction.response.send_message("You can't warn bots.", ephemeral=True)
            return
        if user.id == interaction.user.id:
            await interaction.response.send_message("You can't warn yourself.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await bot.db.seed_defaults_if_empty(interaction.guild.id)
        warn_id = await bot.db.add_warning(
            interaction.guild.id, user.id, interaction.user.id, reason
        )
        count = await bot.db.warning_count(interaction.guild.id, user.id)
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="warn",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"warning_id": warn_id, "active_count": count},
        )
        escalation = await _apply_escalation(
            bot, interaction.guild, user, interaction.user, count
        )

        # DM the user (best effort)
        try:
            dm_embed = ember_embed(
                title=f"Warning in {interaction.guild.name}",
                description=f"Reason: {reason or '(none)'}\nYou now have {count} active warning(s).",
            )
            await user.send(embed=dm_embed)
        except (discord.Forbidden, discord.HTTPException):
            pass

        extra = [("Active Warnings", str(count))]
        if escalation:
            extra.append(("Auto-Action", escalation))
        await logging_events.post_mod_log(
            bot,
            interaction.guild,
            action="warn",
            moderator=interaction.user,
            target=user,
            reason=reason,
            extra_fields=extra,
        )

        confirm = f"Warned {user.mention}. They now have {count} active warning(s)."
        if escalation:
            confirm += f"\nAuto-action triggered: `{escalation}`."
        await interaction.followup.send(confirm, ephemeral=True)

    @bot.tree.command(description="List active warnings for a user.")
    @app_commands.describe(user="Member to look up")
    @app_commands.default_permissions(manage_messages=True)
    async def warnings(interaction: discord.Interaction, user: discord.Member) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        rows = await bot.db.active_warnings(interaction.guild.id, user.id)
        if not rows:
            await interaction.response.send_message(
                f"{user.mention} has no active warnings.", ephemeral=True
            )
            return
        embed = ember_embed(title=f"Warnings for {user.display_name}")
        for wid, mod_id, reason, ts in rows[:25]:
            embed.add_field(
                name=f"#{wid}",
                value=f"By <@{mod_id}> on <t:{ts}:f>\nReason: {truncate(reason or '(none)', 500)}",
                inline=False,
            )
        embed.set_footer(text=f"{len(rows)} active warning(s)")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(name="warn-remove", description="Remove an active warning by ID.")
    @app_commands.describe(id="Warning ID (see /warnings)")
    @app_commands.default_permissions(manage_messages=True)
    async def warn_remove(interaction: discord.Interaction, id: int) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        ok = await bot.db.deactivate_warning(interaction.guild.id, id)
        if not ok:
            await interaction.response.send_message(
                f"No active warning `#{id}` found.", ephemeral=True
            )
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="warn-remove",
            moderator_id=interaction.user.id,
            target_id=None,
            reason=None,
            metadata={"warning_id": id},
        )
        await logging_events.post_mod_log(
            bot,
            interaction.guild,
            action="warn-remove",
            moderator=interaction.user,
            target=None,
            reason=f"Warning #{id} cleared",
        )
        await interaction.response.send_message(
            f"Cleared warning `#{id}`.", ephemeral=True
        )

    @bot.tree.command(description="Kick a user from the server.")
    @app_commands.describe(user="Member to kick", reason="Reason")
    @app_commands.default_permissions(kick_members=True)
    async def kick(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if await _refuse_unrankable(interaction, user):
            return
        # DM before kick so the message arrives while the user can still see it.
        await safe_dm(
            user,
            ember_embed(
                title=f"Kicked from {interaction.guild.name}",
                description=(
                    f"Reason: {reason or '(none)'}\n"
                    "You may rejoin if you have an invite."
                ),
            ),
        )
        try:
            await user.kick(reason=f"By {interaction.user}: {reason or 'no reason'}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to kick that user.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Kick failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="kick",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="kick",
            moderator=interaction.user, target=user, reason=reason,
        )
        await interaction.response.send_message(
            f"Kicked {user.mention}.", ephemeral=True
        )

    @bot.tree.command(description="Ban a user from the server. Use duration for temp bans.")
    @app_commands.describe(
        user="Member to ban",
        reason="Reason",
        duration="Duration for temp ban (e.g. 1h, 1d, 1w, 43h). Leave blank for permanent.",
        delete_message_days="Days of recent messages to delete (0-7)",
    )
    @app_commands.default_permissions(ban_members=True)
    async def ban(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
        duration: Optional[str] = None,
        delete_message_days: Optional[int] = 0,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if await _refuse_unrankable(interaction, user):
            return
        dmd = max(0, min(7, int(delete_message_days or 0)))

        # Parse duration if provided
        secs: Optional[int] = None
        if duration:
            secs = parse_duration(duration)
            if not secs or secs < 60:
                await interaction.response.send_message(
                    "Could not parse duration, or it is under 1 minute. "
                    "Try `1h`, `1d`, `1w`, `43h`, `2h30m`.",
                    ephemeral=True,
                )
                return

        duration_text = (
            f"for {format_duration(secs)}" if secs else "permanently"
        )

        # DM before ban so the message arrives while we share the server.
        await safe_dm(
            user,
            ember_embed(
                title=f"Banned from {interaction.guild.name}",
                description=(
                    f"You have been banned {duration_text}.\n"
                    f"Reason: {reason or '(none)'}"
                    + (
                        "\n\nYou will be automatically unbanned when the duration expires."
                        if secs
                        else ""
                    )
                ),
            ),
        )

        try:
            await interaction.guild.ban(
                user,
                reason=f"By {interaction.user}: {reason or 'no reason'}",
                delete_message_days=dmd,
            )
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to ban that user.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Ban failed: `{e}`", ephemeral=True)
            return

        expires_at: Optional[int] = None
        if secs:
            expires_at = int(time.time()) + secs
            await bot.db.add_temp_ban(
                interaction.guild.id, user.id, expires_at, reason, interaction.user.id
            )

        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="ban",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={
                "delete_message_days": dmd,
                "duration_secs": secs,
                "expires_at": expires_at,
            },
        )
        extras = [("Delete Message Days", str(dmd))]
        if secs:
            extras.append(("Duration", format_duration(secs)))
            extras.append(("Expires", f"<t:{expires_at}:R>"))
        await logging_events.post_mod_log(
            bot, interaction.guild, action="ban",
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=extras,
        )
        await interaction.response.send_message(
            f"Banned {user.mention} {duration_text}.", ephemeral=True
        )

    @bot.tree.command(description="Unban a user by ID.")
    @app_commands.describe(user_id="User ID to unban", reason="Reason")
    @app_commands.default_permissions(ban_members=True)
    async def unban(
        interaction: discord.Interaction,
        user_id: str,
        reason: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        try:
            uid = int(user_id)
        except ValueError:
            await interaction.response.send_message(
                "User ID must be a number.", ephemeral=True
            )
            return
        try:
            user_obj = discord.Object(id=uid)
            await interaction.guild.unban(user_obj, reason=f"By {interaction.user}: {reason or 'no reason'}")
        except discord.NotFound:
            await interaction.response.send_message("That user is not banned.", ephemeral=True)
            return
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to unban.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Unban failed: `{e}`", ephemeral=True)
            return
        # Clear any pending temp ban for this user
        await bot.db.remove_temp_ban(interaction.guild.id, uid)
        # DM the user (best effort; may fail if they have no shared mutual server now)
        target_user = None
        try:
            target_user = await interaction.client.fetch_user(uid)
            await safe_dm(
                target_user,
                ember_embed(
                    title=f"Unbanned from {interaction.guild.name}",
                    description=(
                        f"You have been unbanned.\n"
                        f"Reason: {reason or '(none)'}\n"
                        "You may rejoin if you have an invite."
                    ),
                ),
            )
        except (discord.NotFound, discord.HTTPException):
            pass
        # Public unban announcement in welcome channel
        if target_user is not None:
            await logging_events.send_action_embed(
                bot, target_user, "Unbanned", guild=interaction.guild
            )
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="unban",
            moderator_id=interaction.user.id,
            target_id=uid,
            reason=reason,
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="unban",
            moderator=interaction.user, target=None, reason=reason,
            extra_fields=[("Target ID", str(uid))],
        )
        await interaction.response.send_message(
            f"Unbanned `{uid}`.", ephemeral=True
        )

    @bot.tree.command(description="Timeout a user (max 28 days).")
    @app_commands.describe(
        user="Member to timeout",
        duration="Duration (e.g. 10m, 1h, 1d, 2h30m)",
        reason="Reason",
    )
    @app_commands.default_permissions(moderate_members=True)
    async def timeout(
        interaction: discord.Interaction,
        user: discord.Member,
        duration: str,
        reason: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if await _refuse_unrankable(interaction, user):
            return
        secs = parse_duration(duration)
        if not secs:
            await interaction.response.send_message(
                "Could not parse duration. Try `10m`, `1h`, `1d`, `2h30m`.",
                ephemeral=True,
            )
            return
        secs = min(secs, MAX_TIMEOUT_SECS)
        until = discord.utils.utcnow() + timedelta(seconds=secs)
        try:
            await user.timeout(until, reason=f"By {interaction.user}: {reason or 'no reason'}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to timeout that user.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Timeout failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="timeout",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"duration_secs": secs},
        )
        await safe_dm(
            user,
            ember_embed(
                title=f"Timed out in {interaction.guild.name}",
                description=(
                    f"You have been timed out for **{format_duration(secs)}**.\n"
                    f"Reason: {reason or '(none)'}"
                ),
            ),
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="timeout",
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=[("Duration", format_duration(secs))],
        )
        await interaction.response.send_message(
            f"Timed out {user.mention} for {format_duration(secs)}.", ephemeral=True
        )

    @bot.tree.command(description="Remove a user's timeout.")
    @app_commands.describe(user="Member to remove timeout from")
    @app_commands.default_permissions(moderate_members=True)
    async def untimeout(interaction: discord.Interaction, user: discord.Member) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        try:
            await user.timeout(None, reason=f"By {interaction.user}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="untimeout",
            moderator_id=interaction.user.id,
            target_id=user.id,
        )
        await safe_dm(
            user,
            ember_embed(
                title=f"Timeout cleared in {interaction.guild.name}",
                description="Your timeout has been removed. You can talk again.",
            ),
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="untimeout",
            moderator=interaction.user, target=user,
        )
        await interaction.response.send_message(
            f"Cleared timeout for {user.mention}.", ephemeral=True
        )

    @bot.tree.command(description="Bulk-delete recent messages in this channel.")
    @app_commands.describe(
        count="Number of messages to delete (1-100)",
        user="Optional: only delete messages from this user",
    )
    @app_commands.default_permissions(manage_messages=True)
    async def purge(
        interaction: discord.Interaction,
        count: int,
        user: Optional[discord.Member] = None,
    ) -> None:
        if not isinstance(interaction.channel, (discord.TextChannel, discord.Thread)):
            await interaction.response.send_message(
                "Use this in a text channel.", ephemeral=True
            )
            return
        n = max(1, min(100, count))
        await interaction.response.defer(ephemeral=True)
        check = (lambda m: m.author.id == user.id) if user else (lambda m: True)
        try:
            deleted = await interaction.channel.purge(limit=n, check=check)
        except discord.Forbidden:
            await interaction.followup.send("Missing Manage Messages.", ephemeral=True)
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"Purge failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="purge",
            moderator_id=interaction.user.id,
            target_id=user.id if user else None,
            metadata={"requested": n, "deleted": len(deleted), "channel_id": interaction.channel.id},
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="purge",
            moderator=interaction.user, target=user,
            extra_fields=[
                ("Channel", interaction.channel.mention),
                ("Deleted", str(len(deleted))),
            ],
        )
        await interaction.followup.send(
            f"Deleted {len(deleted)} message(s).", ephemeral=True
        )

    @bot.tree.command(description="Set slowmode in this channel.")
    @app_commands.describe(duration="Duration (e.g. 5s, 30s, 1m). Use 0 to disable.")
    @app_commands.default_permissions(manage_channels=True)
    async def slowmode(interaction: discord.Interaction, duration: str) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use this in a text channel.", ephemeral=True
            )
            return
        if duration.strip() in ("0", "off", "none"):
            secs = 0
        else:
            secs = parse_duration(duration) or 0
        if secs > 21600:
            secs = 21600  # Discord cap
        try:
            await interaction.channel.edit(slowmode_delay=secs)
        except discord.Forbidden:
            await interaction.response.send_message("Missing Manage Channels.", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=interaction.guild.id,
            action="slowmode",
            moderator_id=interaction.user.id,
            metadata={"channel_id": interaction.channel.id, "secs": secs},
        )
        await logging_events.post_mod_log(
            bot, interaction.guild, action="slowmode",
            moderator=interaction.user,
            extra_fields=[
                ("Channel", interaction.channel.mention),
                ("Delay", f"{secs}s" if secs else "off"),
            ],
        )
        await interaction.response.send_message(
            f"Slowmode set to `{secs}s`." if secs else "Slowmode disabled.",
            ephemeral=True,
        )

    @bot.tree.command(description="Lock this channel (deny @everyone send_messages).")
    @app_commands.default_permissions(manage_channels=True)
    async def lockdown(interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use this in a text channel.", ephemeral=True
            )
            return
        guild = interaction.guild
        overwrite = interaction.channel.overwrites_for(guild.default_role)
        overwrite.send_messages = False
        try:
            await interaction.channel.set_permissions(
                guild.default_role,
                overwrite=overwrite,
                reason=f"Lockdown by {interaction.user}",
            )
        except discord.Forbidden:
            await interaction.response.send_message("Missing Manage Channels.", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action="lockdown",
            moderator_id=interaction.user.id,
            metadata={"channel_id": interaction.channel.id},
        )
        await logging_events.post_mod_log(
            bot, guild, action="lockdown",
            moderator=interaction.user,
            extra_fields=[("Channel", interaction.channel.mention)],
        )
        await interaction.response.send_message(
            f"Locked {interaction.channel.mention}.", ephemeral=True
        )

    @bot.tree.command(description="Unlock this channel (clear @everyone send_messages override).")
    @app_commands.default_permissions(manage_channels=True)
    async def unlock(interaction: discord.Interaction) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await interaction.response.send_message(
                "Use this in a text channel.", ephemeral=True
            )
            return
        guild = interaction.guild
        overwrite = interaction.channel.overwrites_for(guild.default_role)
        overwrite.send_messages = None
        try:
            await interaction.channel.set_permissions(
                guild.default_role,
                overwrite=overwrite,
                reason=f"Unlock by {interaction.user}",
            )
        except discord.Forbidden:
            await interaction.response.send_message("Missing Manage Channels.", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action="unlock",
            moderator_id=interaction.user.id,
            metadata={"channel_id": interaction.channel.id},
        )
        await logging_events.post_mod_log(
            bot, guild, action="unlock",
            moderator=interaction.user,
            extra_fields=[("Channel", interaction.channel.mention)],
        )
        await interaction.response.send_message(
            f"Unlocked {interaction.channel.mention}.", ephemeral=True
        )

    @bot.tree.command(description="Ban and immediately unban a member to delete their recent messages.")
    @app_commands.describe(
        user="Member to softban",
        reason="Reason",
        delete_message_days="Days of recent messages to delete (1-7, default 1)",
    )
    @app_commands.default_permissions(ban_members=True)
    async def softban(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
        delete_message_days: Optional[int] = 1,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if await _refuse_unrankable(interaction, user):
            return
        dmd = max(1, min(7, int(delete_message_days or 1)))
        await interaction.response.defer(ephemeral=True)
        await safe_dm(
            user,
            ember_embed(
                title=f"Removed from {guild.name}",
                description=(
                    "You have been removed and your recent messages deleted.\n"
                    f"Reason: {reason or '(none)'}\n"
                    "You may rejoin if you have an invite."
                ),
            ),
        )
        audit = f"Softban by {interaction.user}: {reason or 'no reason'}"
        try:
            await guild.ban(user, reason=audit, delete_message_seconds=dmd * 86400)
        except discord.Forbidden:
            await interaction.followup.send(
                "I don't have permission to ban that user.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.followup.send(f"Softban failed: `{e}`", ephemeral=True)
            return
        try:
            await guild.unban(user, reason=audit)
        except discord.HTTPException as e:
            await bot.db.record_action(
                guild_id=guild.id,
                action="ban",
                moderator_id=interaction.user.id,
                target_id=user.id,
                reason=reason,
                metadata={"delete_message_days": dmd, "softban_unban_failed": str(e)},
            )
            await interaction.followup.send(
                f"Ban succeeded but the unban failed: `{e}`. {user.mention} is still banned, use /unban.",
                ephemeral=True,
            )
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action="softban",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"delete_message_days": dmd},
        )
        await logging_events.post_mod_log(
            bot, guild, action="softban",
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=[("Delete Message Days", str(dmd))],
        )
        await interaction.followup.send(
            f"Softbanned {user.mention} and deleted {dmd} day(s) of messages.", ephemeral=True
        )

    @bot.tree.command(description="Change or reset a member's nickname.")
    @app_commands.describe(user="Member to rename", nickname="New nickname. Leave blank to reset.")
    @app_commands.default_permissions(manage_nicknames=True)
    async def nick(
        interaction: discord.Interaction,
        user: discord.Member,
        nickname: Optional[str] = None,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if user.id != interaction.user.id and await _refuse_unrankable(interaction, user):
            return
        new_nick = (nickname or "").strip() or None
        if new_nick and len(new_nick) > 32:
            await interaction.response.send_message(
                "Nicknames must be 32 characters or fewer.", ephemeral=True
            )
            return
        before = user.nick
        try:
            await user.edit(nick=new_nick, reason=f"By {interaction.user}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to change that member's nickname.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"Nickname change failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action="nick",
            moderator_id=interaction.user.id,
            target_id=user.id,
            metadata={"before": before, "after": new_nick},
        )
        await logging_events.post_mod_log(
            bot, guild, action="nick",
            moderator=interaction.user, target=user,
            extra_fields=[("Before", before or "(none)"), ("After", new_nick or "(none)")],
        )
        await interaction.response.send_message(
            f"Nickname for {user.mention} set to `{new_nick}`." if new_nick
            else f"Nickname for {user.mention} reset.",
            ephemeral=True,
        )

    @bot.tree.command(name="warn-clear", description="Clear all active warnings for a user.")
    @app_commands.describe(user="Member whose warnings to clear", reason="Reason")
    @app_commands.default_permissions(manage_messages=True)
    async def warn_clear(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        cleared = await bot.db.clear_warnings(guild.id, user.id)
        if not cleared:
            await interaction.response.send_message(
                f"{user.mention} has no active warnings.", ephemeral=True
            )
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action="warn-clear",
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"cleared": cleared},
        )
        await logging_events.post_mod_log(
            bot, guild, action="warn-clear",
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=[("Cleared", str(cleared))],
        )
        await interaction.response.send_message(
            f"Cleared {cleared} warning(s) for {user.mention}.", ephemeral=True
        )

    async def _voice_action(
        interaction: discord.Interaction,
        user: discord.Member,
        action: str,
        reason: Optional[str],
        apply,
        confirm: str,
    ) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if await _refuse_unrankable(interaction, user):
            return
        if not user.voice or not user.voice.channel:
            await interaction.response.send_message(
                f"{user.mention} is not in a voice channel.", ephemeral=True
            )
            return
        channel = user.voice.channel
        try:
            await apply(reason=f"By {interaction.user}: {reason or 'no reason'}")
        except discord.Forbidden:
            await interaction.response.send_message(
                "I don't have permission to do that in voice.", ephemeral=True
            )
            return
        except discord.HTTPException as e:
            await interaction.response.send_message(f"{action} failed: `{e}`", ephemeral=True)
            return
        await bot.db.record_action(
            guild_id=guild.id,
            action=action,
            moderator_id=interaction.user.id,
            target_id=user.id,
            reason=reason,
            metadata={"channel_id": channel.id},
        )
        await logging_events.post_mod_log(
            bot, guild, action=action,
            moderator=interaction.user, target=user, reason=reason,
            extra_fields=[("Channel", channel.mention)],
        )
        await interaction.response.send_message(confirm.format(user=user.mention), ephemeral=True)

    @bot.tree.command(name="voice-kick", description="Disconnect a member from voice.")
    @app_commands.describe(user="Member to disconnect", reason="Reason")
    @app_commands.default_permissions(move_members=True)
    async def voice_kick(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        await _voice_action(
            interaction, user, "voice-kick", reason,
            lambda reason: user.move_to(None, reason=reason),
            "Disconnected {user} from voice.",
        )

    @bot.tree.command(name="voice-mute", description="Server-mute a member in voice.")
    @app_commands.describe(user="Member to server-mute", reason="Reason")
    @app_commands.default_permissions(mute_members=True)
    async def voice_mute(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        await _voice_action(
            interaction, user, "voice-mute", reason,
            lambda reason: user.edit(mute=True, reason=reason),
            "Server-muted {user}.",
        )

    @bot.tree.command(name="voice-unmute", description="Remove a member's server mute in voice.")
    @app_commands.describe(user="Member to unmute", reason="Reason")
    @app_commands.default_permissions(mute_members=True)
    async def voice_unmute(
        interaction: discord.Interaction,
        user: discord.Member,
        reason: Optional[str] = None,
    ) -> None:
        await _voice_action(
            interaction, user, "voice-unmute", reason,
            lambda reason: user.edit(mute=False, reason=reason),
            "Removed server mute for {user}.",
        )
