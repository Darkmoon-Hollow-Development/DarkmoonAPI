"""Raid protection: account-age gate + /raidmode panic toggle.

evaluate_join() is called from logging_events.on_member_join before the
welcome message. If it returns a reason string, the member is kicked and
the welcome embed is skipped.
"""

import logging
import time
from typing import Optional

import discord
from discord import app_commands

from .helpers import ember_embed, format_duration, parse_duration

log = logging.getLogger("emberbot.raid")

KEY_MIN_AGE = "raid_min_account_age_days"
KEY_RAID_UNTIL = "raid_mode_until"
KEY_RAID_REASON = "raid_mode_reason"


async def evaluate_join(bot, member: discord.Member) -> Optional[str]:
    """Return a kick reason string if the member should be auto-removed, else None."""
    if member.bot:
        return None
    gid = member.guild.id

    # Raid mode (panic toggle) takes precedence.
    raid_until_raw = await bot.db.get_config(gid, KEY_RAID_UNTIL)
    if raid_until_raw:
        try:
            until = int(raid_until_raw)
        except ValueError:
            until = 0
        if int(time.time()) < until:
            extra = await bot.db.get_config(gid, KEY_RAID_REASON) or "raid mode active"
            return f"Raid mode active ({extra})"

    # Account age gate.
    age_raw = await bot.db.get_config(gid, KEY_MIN_AGE)
    if age_raw:
        try:
            min_days = int(age_raw)
        except ValueError:
            min_days = 0
        if min_days > 0:
            age_days = (discord.utils.utcnow() - member.created_at).days
            if age_days < min_days:
                return f"Account too new ({age_days}d, minimum {min_days}d)"
    return None


async def kick_for_raid(bot, member: discord.Member, reason: str) -> None:
    from . import logging_events  # local import to avoid cycle
    try:
        await member.send(
            embed=ember_embed(
                title=f"Cannot join {member.guild.name}",
                description=(
                    f"Reason: {reason}\n"
                    "Try again later, or contact the server staff if you believe this is a mistake."
                ),
            )
        )
    except (discord.Forbidden, discord.HTTPException, AttributeError):
        pass
    try:
        await member.kick(reason=f"Raid protection: {reason}")
        log.info("Raid kick: %s (%s) — %s", member, member.id, reason)
    except discord.Forbidden:
        log.warning("No permission to raid-kick %s", member.id)
        return
    except discord.HTTPException as e:
        log.warning("Raid kick failed for %s: %s", member.id, e)
        return
    try:
        await bot.db.record_action(
            guild_id=member.guild.id,
            action="raid_kick",
            moderator_id=bot.user.id if bot.user else 0,
            target_id=member.id,
            reason=reason,
        )
    except Exception:
        log.exception("record_action failed for raid kick")
    try:
        await logging_events.post_mod_log(
            bot, member.guild,
            action="raid kick (auto)",
            moderator=bot.user,
            target=member,
            reason=reason,
            extra_fields=[
                ("Account Age",
                 f"{(discord.utils.utcnow() - member.created_at).days}d"),
            ],
        )
    except Exception:
        log.exception("post_mod_log failed for raid kick")


def register(bot) -> None:

    @bot.tree.command(name="raidmode", description="Toggle the raid-protection panic mode.")
    @app_commands.describe(
        action="Turn on, off, or show status",
        duration="If turning on: how long (e.g. 1h, 30m, 1d). Default 1h.",
        reason="Optional short reason shown to kicked joiners",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="on", value="on"),
            app_commands.Choice(name="off", value="off"),
            app_commands.Choice(name="status", value="status"),
        ]
    )
    @app_commands.default_permissions(ban_members=True)
    async def raidmode(
        interaction: discord.Interaction,
        action: app_commands.Choice[str],
        duration: Optional[str] = None,
        reason: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        gid = interaction.guild.id

        if action.value == "off":
            await bot.db.set_config(gid, KEY_RAID_UNTIL, None)
            await bot.db.set_config(gid, KEY_RAID_REASON, None)
            await interaction.response.send_message(
                "Raid mode disabled.", ephemeral=True
            )
            return

        if action.value == "status":
            raw = await bot.db.get_config(gid, KEY_RAID_UNTIL)
            now = int(time.time())
            if raw and int(raw) > now:
                until = int(raw)
                r = await bot.db.get_config(gid, KEY_RAID_REASON) or "(none)"
                age_raw = await bot.db.get_config(gid, KEY_MIN_AGE) or "0"
                await interaction.response.send_message(
                    f"Raid mode: **ON** until <t:{until}:f> (<t:{until}:R>)\n"
                    f"Reason: {r}\n"
                    f"Account age gate: {age_raw} day(s) minimum.",
                    ephemeral=True,
                )
            else:
                age_raw = await bot.db.get_config(gid, KEY_MIN_AGE) or "0"
                await interaction.response.send_message(
                    f"Raid mode: **off**\n"
                    f"Account age gate: {age_raw} day(s) minimum.",
                    ephemeral=True,
                )
            return

        # action == "on"
        secs = parse_duration(duration) if duration else 3600
        if not secs or secs < 60:
            await interaction.response.send_message(
                "Duration must be at least 1 minute (e.g. `30m`, `1h`, `1d`).",
                ephemeral=True,
            )
            return
        expires_at = int(time.time()) + secs
        await bot.db.set_config(gid, KEY_RAID_UNTIL, str(expires_at))
        if reason:
            await bot.db.set_config(gid, KEY_RAID_REASON, reason)
        else:
            await bot.db.set_config(gid, KEY_RAID_REASON, None)
        await interaction.response.send_message(
            f"Raid mode **ON** for {format_duration(secs)}. "
            f"Ends <t:{expires_at}:R>.\n"
            "All new joiners will be auto-kicked until then.",
            ephemeral=True,
        )

    @bot.tree.command(
        name="set-account-age-gate",
        description="Minimum account age (in days) required to join. 0 disables.",
    )
    @app_commands.describe(days="Minimum account age in days. Use 0 to disable.")
    @app_commands.default_permissions(manage_guild=True)
    async def set_age_gate(interaction: discord.Interaction, days: int) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if days < 0 or days > 365:
            await interaction.response.send_message(
                "Days must be between 0 and 365.", ephemeral=True
            )
            return
        await bot.db.set_config(
            interaction.guild.id, KEY_MIN_AGE,
            str(days) if days > 0 else None,
        )
        if days > 0:
            await interaction.response.send_message(
                f"Account-age gate set: joiners must be at least {days} day(s) old.",
                ephemeral=True,
            )
        else:
            await interaction.response.send_message(
                "Account-age gate disabled.", ephemeral=True
            )
