"""Read-only mod info commands: /userinfo and /modhistory."""

import logging
from datetime import timedelta

import discord
from discord import app_commands

from .helpers import ember_embed, truncate

log = logging.getLogger("emberbot.info")


def _human_age(td: timedelta) -> str:
    days = td.days
    if days >= 365:
        years = days // 365
        rem = days % 365
        return f"{years}y {rem}d"
    if days >= 30:
        months = days // 30
        rem = days % 30
        return f"{months}mo {rem}d"
    if days >= 1:
        return f"{days}d"
    hours = td.seconds // 3600
    return f"{hours}h" if hours else f"{td.seconds // 60}m"


def register(bot) -> None:

    @bot.tree.command(description="Show a user's profile, stats, and mod summary.")
    @app_commands.describe(user="Member to inspect")
    @app_commands.default_permissions(manage_messages=True)
    async def userinfo(interaction: discord.Interaction, user: discord.Member) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        now = discord.utils.utcnow()
        account_age = now - user.created_at
        embed = ember_embed(title=f"User Info — {user.display_name}")
        embed.set_thumbnail(url=user.display_avatar.url)
        embed.add_field(
            name="User",
            value=f"{user.mention} ({user.name})\n`{user.id}`",
            inline=False,
        )
        embed.add_field(
            name="Account Created",
            value=f"<t:{int(user.created_at.timestamp())}:f>\n({_human_age(account_age)} ago)",
            inline=True,
        )
        if user.joined_at:
            in_server = now - user.joined_at
            embed.add_field(
                name="Joined Server",
                value=f"<t:{int(user.joined_at.timestamp())}:f>\n({_human_age(in_server)} ago)",
                inline=True,
            )
        else:
            embed.add_field(name="Joined Server", value="(unknown)", inline=True)

        # Roles (skip @everyone)
        roles = [r for r in user.roles if r.name != "@everyone"]
        if roles:
            role_text = ", ".join(r.mention for r in roles[:20])
            if len(roles) > 20:
                role_text += f" (+{len(roles) - 20} more)"
            embed.add_field(name=f"Roles ({len(roles)})", value=role_text, inline=False)

        # Stats
        try:
            stats = await bot.db.get_user_stats(interaction.guild.id, user.id)
        except Exception:
            stats = None
        msg_count = stats[0] if stats else 0
        last_seen = (
            f"<t:{stats[2]}:R>" if stats and stats[2] else "(no messages tracked)"
        )
        embed.add_field(name="Messages Sent", value=str(msg_count), inline=True)
        embed.add_field(name="Last Message", value=last_seen, inline=True)

        # Mod data
        try:
            warns = await bot.db.warning_count(interaction.guild.id, user.id)
        except Exception:
            warns = 0
        try:
            notes = await bot.db.note_count(interaction.guild.id, user.id)
        except Exception:
            notes = 0
        try:
            actions = await bot.db.mod_action_count(interaction.guild.id, user.id)
        except Exception:
            actions = 0
        embed.add_field(name="Active Warnings", value=str(warns), inline=True)
        embed.add_field(name="Mod Notes", value=str(notes), inline=True)
        embed.add_field(name="Total Mod Actions", value=str(actions), inline=True)

        # Timeout state
        if user.timed_out_until and user.timed_out_until > now:
            remaining = user.timed_out_until - now
            embed.add_field(
                name="Currently Timed Out",
                value=f"until <t:{int(user.timed_out_until.timestamp())}:R>",
                inline=False,
            )

        if user.bot:
            embed.add_field(name="Type", value="Bot", inline=True)
        embed.set_footer(text=f"User ID: {user.id}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(description="Show recent mod actions taken against a user.")
    @app_commands.describe(user="Member to look up")
    @app_commands.default_permissions(manage_messages=True)
    async def modhistory(interaction: discord.Interaction, user: discord.Member) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        rows = await bot.db.list_mod_actions(interaction.guild.id, user.id, limit=25)
        total = await bot.db.mod_action_count(interaction.guild.id, user.id)
        if not rows:
            await interaction.response.send_message(
                f"No mod actions on record for {user.mention}.", ephemeral=True
            )
            return
        embed = ember_embed(title=f"Mod History — {user.display_name}")
        embed.set_thumbnail(url=user.display_avatar.url)
        for aid, action, mod_id, reason, ts in rows:
            embed.add_field(
                name=f"#{aid} — {action}",
                value=(
                    f"By <@{mod_id}> on <t:{ts}:f>\n"
                    f"Reason: {truncate(reason or '(none)', 500)}"
                ),
                inline=False,
            )
        suffix = f" — showing latest 25 of {total}" if total > 25 else ""
        embed.set_footer(text=f"{total} total action(s){suffix}")
        await interaction.response.send_message(embed=embed, ephemeral=True)
