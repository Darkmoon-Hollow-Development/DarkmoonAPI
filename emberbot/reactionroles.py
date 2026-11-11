import logging
from typing import Optional

import discord
from discord import app_commands

from .helpers import ember_embed, emoji_key, parse_message_link

log = logging.getLogger("emberbot.reactionroles")


def register(bot) -> None:
    group = app_commands.Group(
        name="reactionrole",
        description="Manage reaction-to-role bindings on messages.",
        default_permissions=discord.Permissions(manage_roles=True),
    )

    @group.command(name="create", description="Bind an emoji on a message to a role.")
    @app_commands.describe(
        message_link="Right-click a message -> Copy Message Link",
        emoji="Emoji (unicode or :name:)",
        role="Role to assign when this reaction is added",
    )
    async def create(
        interaction: discord.Interaction,
        message_link: str,
        emoji: str,
        role: discord.Role,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        parsed = parse_message_link(message_link)
        if not parsed:
            await interaction.response.send_message(
                "Could not parse that message link.", ephemeral=True
            )
            return
        guild_id, channel_id, message_id = parsed
        if guild_id != interaction.guild.id:
            await interaction.response.send_message(
                "That message is from another server.", ephemeral=True
            )
            return
        if role >= interaction.guild.me.top_role:
            await interaction.response.send_message(
                "I can't assign that role (it's at or above my highest role).",
                ephemeral=True,
            )
            return
        channel = interaction.guild.get_channel(channel_id)
        if channel is None:
            await interaction.response.send_message(
                "I can't see that channel.", ephemeral=True
            )
            return
        try:
            message = await channel.fetch_message(message_id)
        except (discord.NotFound, discord.Forbidden) as e:
            await interaction.response.send_message(f"Couldn't fetch message: `{e}`", ephemeral=True)
            return
        emoji_str = emoji.strip()
        try:
            await message.add_reaction(emoji_str)
        except (discord.HTTPException, discord.NotFound) as e:
            await interaction.response.send_message(
                f"Couldn't add that reaction (is the emoji valid?): `{e}`",
                ephemeral=True,
            )
            return
        await bot.db.add_reaction_role(
            interaction.guild.id, channel_id, message_id, emoji_str, role.id
        )
        await interaction.response.send_message(
            f"Bound {emoji_str} on [message]({message.jump_url}) to {role.mention}.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @group.command(name="remove", description="Remove a reaction-role binding.")
    @app_commands.describe(message_link="Message link", emoji="Emoji")
    async def remove(
        interaction: discord.Interaction, message_link: str, emoji: str
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        parsed = parse_message_link(message_link)
        if not parsed:
            await interaction.response.send_message(
                "Could not parse that message link.", ephemeral=True
            )
            return
        _, _, message_id = parsed
        ok = await bot.db.remove_reaction_role(message_id, emoji.strip())
        await interaction.response.send_message(
            "Removed." if ok else "No such binding.", ephemeral=True
        )

    @group.command(name="list", description="List all reaction-role bindings in this server.")
    async def list_cmd(interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        rows = await bot.db.list_reaction_roles(interaction.guild.id)
        if not rows:
            await interaction.response.send_message(
                "No reaction-role bindings.", ephemeral=True
            )
            return
        embed = ember_embed(title="Reaction Roles")
        for channel_id, message_id, emoji, role_id in rows[:25]:
            embed.add_field(
                name=f"{emoji} -> <@&{role_id}>",
                value=f"<#{channel_id}> / msg `{message_id}`",
                inline=False,
            )
        await interaction.response.send_message(
            embed=embed,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    bot.tree.add_command(group)

    async def on_raw_reaction_add(payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None or payload.member is None or payload.member.bot:
            return
        binding = await bot.db.get_reaction_role(payload.message_id, emoji_key(payload.emoji))
        if not binding:
            return
        guild_id, role_id = binding
        if guild_id != payload.guild_id:
            return
        guild = bot.get_guild(payload.guild_id)
        if guild is None:
            return
        role = guild.get_role(role_id)
        if role is None:
            return
        try:
            await payload.member.add_roles(role, reason="Reaction role")
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to add reaction role %s to %s", role_id, payload.user_id)

    async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent) -> None:
        if payload.guild_id is None:
            return
        binding = await bot.db.get_reaction_role(payload.message_id, emoji_key(payload.emoji))
        if not binding:
            return
        guild_id, role_id = binding
        if guild_id != payload.guild_id:
            return
        guild = bot.get_guild(payload.guild_id)
        if guild is None:
            return
        member = guild.get_member(payload.user_id)
        if member is None or member.bot:
            return
        role = guild.get_role(role_id)
        if role is None:
            return
        try:
            await member.remove_roles(role, reason="Reaction role removed")
        except (discord.Forbidden, discord.HTTPException):
            log.exception("Failed to remove reaction role %s from %s", role_id, payload.user_id)

    bot.add_listener(on_raw_reaction_add, "on_raw_reaction_add")
    bot.add_listener(on_raw_reaction_remove, "on_raw_reaction_remove")
