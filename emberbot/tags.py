from typing import Optional

import discord
from discord import app_commands

from .helpers import ember_embed, render_template, truncate


def register(bot) -> None:

    @bot.tree.command(description="Recall a saved tag by name.")
    @app_commands.describe(name="Tag name")
    async def tag(interaction: discord.Interaction, name: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        row = await bot.db.get_tag(interaction.guild.id, name)
        if not row:
            await interaction.response.send_message(
                f"No tag named `{name}`.", ephemeral=True
            )
            return
        content = row[0]
        rendered = render_template(content, interaction.user, interaction.guild)
        await bot.db.bump_tag_uses(interaction.guild.id, name)
        # Allow only the caller's own mention if it appears via {user}
        allowed = discord.AllowedMentions(
            users=[interaction.user] if isinstance(interaction.user, discord.Member) else False,
            everyone=False,
            roles=False,
        )
        await interaction.response.send_message(rendered, allowed_mentions=allowed)

    @bot.tree.command(name="tag-create", description="Create a new tag.")
    @app_commands.describe(name="Tag name", content="Tag content")
    @app_commands.default_permissions(manage_messages=True)
    async def tag_create(
        interaction: discord.Interaction, name: str, content: str
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        name = name.strip().lower()
        if not name or len(name) > 64:
            await interaction.response.send_message(
                "Name must be 1-64 chars.", ephemeral=True
            )
            return
        if len(content) > 2000:
            await interaction.response.send_message(
                "Content must be 2000 chars or fewer.", ephemeral=True
            )
            return
        ok = await bot.db.create_tag(interaction.guild.id, name, content, interaction.user.id)
        if not ok:
            await interaction.response.send_message(
                f"Tag `{name}` already exists. Use `/tag-edit` to change it.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"Created tag `{name}`.", ephemeral=True
        )

    @bot.tree.command(name="tag-edit", description="Edit an existing tag.")
    @app_commands.describe(name="Tag name", content="New content")
    @app_commands.default_permissions(manage_messages=True)
    async def tag_edit(
        interaction: discord.Interaction, name: str, content: str
    ) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        if len(content) > 2000:
            await interaction.response.send_message(
                "Content must be 2000 chars or fewer.", ephemeral=True
            )
            return
        ok = await bot.db.edit_tag(interaction.guild.id, name.strip().lower(), content)
        await interaction.response.send_message(
            f"Updated `{name}`." if ok else f"No tag `{name}` found.",
            ephemeral=True,
        )

    @bot.tree.command(name="tag-delete", description="Delete a tag.")
    @app_commands.describe(name="Tag name")
    @app_commands.default_permissions(manage_messages=True)
    async def tag_delete(interaction: discord.Interaction, name: str) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        ok = await bot.db.delete_tag(interaction.guild.id, name.strip().lower())
        await interaction.response.send_message(
            f"Deleted `{name}`." if ok else f"No tag `{name}` found.",
            ephemeral=True,
        )

    @bot.tree.command(name="tag-list", description="List all tags in this server.")
    async def tag_list(interaction: discord.Interaction) -> None:
        if not interaction.guild:
            await interaction.response.send_message("Guild only.", ephemeral=True)
            return
        rows = await bot.db.list_tags(interaction.guild.id)
        if not rows:
            await interaction.response.send_message(
                "No tags yet. Create one with `/tag-create`.", ephemeral=True
            )
            return
        # Format as a list with usage counts, paginate to 50 at a time
        items = [f"`{name}` ({uses} uses)" for name, uses in rows[:50]]
        embed = ember_embed(
            title=f"Tags ({len(rows)})",
            description="\n".join(items),
        )
        if len(rows) > 50:
            embed.set_footer(text=f"Showing first 50 of {len(rows)}")
        await interaction.response.send_message(embed=embed, ephemeral=True)
