"""Mod-private notes on users. Never DM'd, never shown publicly."""

import logging

import discord
from discord import app_commands

from .helpers import ember_embed, truncate

log = logging.getLogger("emberbot.notes")


def register(bot) -> None:

    @bot.tree.command(name="note-add", description="Add a mod-private note about a user.")
    @app_commands.describe(user="Member to note", content="Note text")
    @app_commands.default_permissions(manage_messages=True)
    async def note_add(
        interaction: discord.Interaction,
        user: discord.Member,
        content: str,
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if len(content) > 1500:
            await interaction.response.send_message(
                "Note content must be 1500 chars or fewer.", ephemeral=True
            )
            return
        nid = await bot.db.add_note(
            interaction.guild.id, user.id, interaction.user.id, content
        )
        await interaction.response.send_message(
            f"Added note `#{nid}` on {user.mention}.", ephemeral=True
        )

    @bot.tree.command(description="List mod-private notes on a user.")
    @app_commands.describe(user="Member to look up")
    @app_commands.default_permissions(manage_messages=True)
    async def notes(interaction: discord.Interaction, user: discord.Member) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        rows = await bot.db.list_notes(interaction.guild.id, user.id)
        if not rows:
            await interaction.response.send_message(
                f"No notes on {user.mention}.", ephemeral=True
            )
            return
        embed = ember_embed(title=f"Notes — {user.display_name}")
        embed.set_thumbnail(url=user.display_avatar.url)
        for nid, author_id, content, ts in rows[:25]:
            embed.add_field(
                name=f"#{nid}",
                value=(
                    f"By <@{author_id}> on <t:{ts}:f>\n"
                    f"{truncate(content, 800)}"
                ),
                inline=False,
            )
        if len(rows) > 25:
            embed.set_footer(text=f"Showing 25 of {len(rows)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @bot.tree.command(name="note-remove", description="Remove a note by ID.")
    @app_commands.describe(id="Note ID (see /notes)")
    @app_commands.default_permissions(manage_messages=True)
    async def note_remove(interaction: discord.Interaction, id: int) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        ok = await bot.db.remove_note(interaction.guild.id, id)
        await interaction.response.send_message(
            f"Removed note `#{id}`." if ok else f"No note `#{id}` found.",
            ephemeral=True,
        )
