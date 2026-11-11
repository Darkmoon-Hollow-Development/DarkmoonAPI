from typing import Optional

import discord
from discord import app_commands

from . import config_store, embed_config, mute
from .helpers import ember_embed, format_duration, parse_duration


FIELD_CHOICES = [
    app_commands.Choice(name=f, value=f) for f in embed_config.FIELDS
]


def register(bot) -> None:
    group = app_commands.Group(
        name="config",
        description="Configure EmberBot logging, welcome/leave embeds, and warning escalation.",
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @group.command(name="set-log-channel", description="Set a log channel (message, member, or mod).")
    @app_commands.describe(
        type="Which log this channel receives",
        channel="Channel that should receive these logs",
    )
    @app_commands.choices(
        type=[
            app_commands.Choice(name="message (edits/deletes)", value="message"),
            app_commands.Choice(name="member (joins/leaves/role changes)", value="member"),
            app_commands.Choice(name="mod (warnings/kicks/bans/timeouts)", value="mod"),
        ]
    )
    async def set_log_channel(
        interaction: discord.Interaction,
        type: app_commands.Choice[str],
        channel: discord.TextChannel,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        await config_store.set_log_channel(bot.db, interaction.guild.id, type.value, channel.id)
        await interaction.response.send_message(
            f"`{type.value}` log channel set to {channel.mention}.", ephemeral=True
        )

    @group.command(name="set-welcome-channel", description="Set the channel where welcome AND leave embeds post.")
    @app_commands.describe(channel="Channel to post welcome/leave embeds in")
    async def set_welcome_channel(
        interaction: discord.Interaction, channel: discord.TextChannel
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        await config_store.set_welcome_channel(bot.db, interaction.guild.id, channel.id)
        await interaction.response.send_message(
            f"Welcome/leave channel set to {channel.mention}.", ephemeral=True
        )

    @group.command(name="set-mute-role", description="Use an existing role as the mute role and apply its channel overwrites.")
    @app_commands.describe(role="Role that muted members receive")
    async def set_mute_role(interaction: discord.Interaction, role: discord.Role) -> None:
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if role >= guild.me.top_role:
            await interaction.response.send_message(
                "That role is at or above my top role, so I could not assign it.", ephemeral=True
            )
            return
        if role.is_default() or role.managed:
            await interaction.response.send_message(
                "Pick a normal role, not @everyone or a managed role.", ephemeral=True
            )
            return
        await interaction.response.defer(ephemeral=True)
        await config_store.set_mute_role(bot.db, guild.id, role.id)
        applied = await mute.apply_overwrites(guild, role)
        await interaction.followup.send(
            f"Mute role set to {role.mention}. Deny overwrites applied on {applied} of {len(guild.channels)} channels.",
            ephemeral=True,
        )

    async def _embed_set(interaction, key: str, field, value: str, kind: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        await embed_config.set_field(bot.db, interaction.guild.id, key, field.value, value)
        await interaction.response.send_message(
            f"{kind} `{field.value}` set.", ephemeral=True
        )

    async def _embed_clear(interaction, key: str, field, kind: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        await embed_config.clear_field(bot.db, interaction.guild.id, key, field.value)
        await interaction.response.send_message(
            f"{kind} `{field.value}` cleared.", ephemeral=True
        )

    async def _embed_show(interaction, key: str, kind: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        cfg = await embed_config.load(bot.db, interaction.guild.id, key)
        if not cfg:
            await interaction.response.send_message(
                f"{kind} embed is not configured. Use `/config {key.split('_')[0]}-set` to add fields.",
                ephemeral=True,
            )
            return
        embed = ember_embed(title=f"{kind} Embed Config")
        for field in embed_config.FIELDS:
            v = cfg.get(field)
            if not v:
                continue
            shown = v if len(v) <= 1024 else v[:1021] + "..."
            embed.add_field(name=field, value=f"```{shown}```", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _embed_preview(interaction, key: str, kind: str) -> None:
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        cfg = await embed_config.load(bot.db, interaction.guild.id, key)
        embed = embed_config.build_embed(cfg, interaction.user)
        if embed is None:
            await interaction.response.send_message(
                f"{kind} embed is not configured.", ephemeral=True
            )
            return
        await interaction.response.send_message(
            content=f"Preview of {kind.lower()} embed (using your account as the joining/leaving member):",
            embed=embed,
            ephemeral=True,
        )

    async def _embed_reset(interaction, key: str, kind: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        await embed_config.reset(bot.db, interaction.guild.id, key)
        await interaction.response.send_message(
            f"{kind} embed config wiped.", ephemeral=True
        )

    # --- Welcome embed ---
    @group.command(name="welcome-set", description="Set a field on the welcome embed.")
    @app_commands.describe(field="Embed field to set", value="New value. Use \\n for newlines.")
    @app_commands.choices(field=FIELD_CHOICES)
    async def welcome_set(interaction, field: app_commands.Choice[str], value: str) -> None:
        await _embed_set(interaction, embed_config.WELCOME_KEY, field, value, "Welcome")

    @group.command(name="welcome-clear", description="Clear a field on the welcome embed.")
    @app_commands.describe(field="Embed field to clear")
    @app_commands.choices(field=FIELD_CHOICES)
    async def welcome_clear(interaction, field: app_commands.Choice[str]) -> None:
        await _embed_clear(interaction, embed_config.WELCOME_KEY, field, "Welcome")

    @group.command(name="welcome-show", description="Show the welcome embed's current config.")
    async def welcome_show(interaction) -> None:
        await _embed_show(interaction, embed_config.WELCOME_KEY, "Welcome")

    @group.command(name="welcome-preview", description="Preview the welcome embed (uses you as the member).")
    async def welcome_preview(interaction) -> None:
        await _embed_preview(interaction, embed_config.WELCOME_KEY, "Welcome")

    @group.command(name="welcome-reset", description="Wipe the welcome embed config.")
    async def welcome_reset(interaction) -> None:
        await _embed_reset(interaction, embed_config.WELCOME_KEY, "Welcome")

    # --- Leave embed ---
    @group.command(name="leave-set", description="Set a field on the leave embed.")
    @app_commands.describe(field="Embed field to set", value="New value. Use \\n for newlines.")
    @app_commands.choices(field=FIELD_CHOICES)
    async def leave_set(interaction, field: app_commands.Choice[str], value: str) -> None:
        await _embed_set(interaction, embed_config.LEAVE_KEY, field, value, "Leave")

    @group.command(name="leave-clear", description="Clear a field on the leave embed.")
    @app_commands.describe(field="Embed field to clear")
    @app_commands.choices(field=FIELD_CHOICES)
    async def leave_clear(interaction, field: app_commands.Choice[str]) -> None:
        await _embed_clear(interaction, embed_config.LEAVE_KEY, field, "Leave")

    @group.command(name="leave-show", description="Show the leave embed's current config.")
    async def leave_show(interaction) -> None:
        await _embed_show(interaction, embed_config.LEAVE_KEY, "Leave")

    @group.command(name="leave-preview", description="Preview the leave embed (uses you as the member).")
    async def leave_preview(interaction) -> None:
        await _embed_preview(interaction, embed_config.LEAVE_KEY, "Leave")

    @group.command(name="leave-reset", description="Wipe the leave embed config.")
    async def leave_reset(interaction) -> None:
        await _embed_reset(interaction, embed_config.LEAVE_KEY, "Leave")

    # --- Warning escalation ---
    @group.command(name="set-warn-action", description="Configure what happens at a given warning count.")
    @app_commands.describe(
        count="Warning count that triggers the action",
        action="Action to take",
        duration="Duration for timeout (e.g. 1h, 30m, 1d). Ignored for kick/ban.",
    )
    @app_commands.choices(
        action=[
            app_commands.Choice(name="timeout", value="timeout"),
            app_commands.Choice(name="kick", value="kick"),
            app_commands.Choice(name="ban", value="ban"),
            app_commands.Choice(name="none (remove threshold)", value="none"),
        ]
    )
    async def set_warn_action(
        interaction: discord.Interaction,
        count: int,
        action: app_commands.Choice[str],
        duration: Optional[str] = None,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if count < 1:
            await interaction.response.send_message(
                "Count must be 1 or greater.", ephemeral=True
            )
            return
        if action.value == "none":
            await bot.db.execute(
                "DELETE FROM warn_escalations WHERE guild_id=? AND warn_count=?",
                (interaction.guild.id, count),
            )
            await interaction.response.send_message(
                f"Removed action at {count} warnings.", ephemeral=True
            )
            return
        dur_secs: Optional[int] = None
        if action.value == "timeout":
            if not duration:
                await interaction.response.send_message(
                    "Timeout requires a duration (e.g. `1h`, `30m`, `1d`). Max 28d.",
                    ephemeral=True,
                )
                return
            dur_secs = parse_duration(duration)
            if not dur_secs:
                await interaction.response.send_message(
                    "Could not parse duration. Try `1h`, `30m`, `1d`, `2h30m`.",
                    ephemeral=True,
                )
                return
            if dur_secs > 28 * 86400:
                dur_secs = 28 * 86400
        await bot.db.set_escalation(interaction.guild.id, count, action.value, dur_secs)
        suffix = f" for {format_duration(dur_secs)}" if dur_secs else ""
        await interaction.response.send_message(
            f"At {count} warnings: `{action.value}{suffix}`.", ephemeral=True
        )

    @group.command(name="show", description="Show the overall bot configuration.")
    async def show(interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        gid = interaction.guild.id
        msg_ch = await config_store.get_log_channel(bot.db, gid, "message")
        mem_ch = await config_store.get_log_channel(bot.db, gid, "member")
        mod_ch = await config_store.get_log_channel(bot.db, gid, "mod")
        wel_ch = await config_store.get_welcome_channel(bot.db, gid)
        mute_role = await config_store.get_mute_role(bot.db, gid)
        escalations = await bot.db.list_escalations(gid)
        welcome_cfg = await embed_config.load(bot.db, gid, embed_config.WELCOME_KEY)
        leave_cfg = await embed_config.load(bot.db, gid, embed_config.LEAVE_KEY)

        embed = ember_embed(title="EmberBot Configuration")
        embed.add_field(
            name="Log Channels",
            value=(
                f"Message: {f'<#{msg_ch}>' if msg_ch else '(not set)'}\n"
                f"Member: {f'<#{mem_ch}>' if mem_ch else '(not set)'}\n"
                f"Mod: {f'<#{mod_ch}>' if mod_ch else '(not set)'}"
            ),
            inline=False,
        )
        embed.add_field(
            name="Welcome/Leave Channel",
            value=f"<#{wel_ch}>" if wel_ch else "(not set)",
            inline=False,
        )
        embed.add_field(
            name="Mute Role",
            value=f"<@&{mute_role}>" if mute_role else "(not set, created on first /mute)",
            inline=False,
        )
        embed.add_field(
            name="Welcome Embed",
            value=f"{len(welcome_cfg)} field(s) configured" if welcome_cfg else "(not configured)",
            inline=True,
        )
        embed.add_field(
            name="Leave Embed",
            value=f"{len(leave_cfg)} field(s) configured" if leave_cfg else "(not configured)",
            inline=True,
        )
        if escalations:
            lines = []
            for count, action, dur in escalations:
                if dur:
                    lines.append(f"{count} warns -> {action} ({format_duration(dur)})")
                else:
                    lines.append(f"{count} warns -> {action}")
            embed.add_field(name="Warning Escalation", value="\n".join(lines), inline=False)
        else:
            embed.add_field(name="Warning Escalation", value="(none configured)", inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    bot.tree.add_command(group)
