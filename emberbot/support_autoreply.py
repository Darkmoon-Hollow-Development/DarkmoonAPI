"""Auto-reply to support/feedback forum posts that are missing required info.

When a new post is created in ``SUPPORT_CHANNEL_ID`` (a Discord forum channel),
the bot inspects the starter message and the post's applied tags, then posts a
single reminder embed (pinging the OP) if any of these hold:

  * The post is tagged as a **bug** but includes no log link (mclo.gs or the
    self-hosted instance) and no uploaded log file  ->  ask for logs. Uploaded
    files count because the mclogs module uploads them automatically.
  * The post has **no mod tag**  ->  remind them to add one if applicable.

Tag classification uses a *denylist* of tag IDs: ``SUPPORT_TYPE_TAG_IDS`` lists
the forum's non-mod (category) tag IDs; every other applied tag is treated as a
mod tag, so new mod tags work with no config change. IDs are used (not names) so
renaming a tag doesn't break the rules.

The decision logic (``is_log_attachment``, ``has_mclogs_link``,
``classify_tags``, ``build_issue_lines``) is pure so it can be unit-tested
without discord.py; ``register`` lazily imports discord and wires the
``on_thread_create`` listener.
"""

import asyncio
import logging
import os
import re

log = logging.getLogger("emberbot.support_autoreply")

EMBER_ORANGE = 0xFF6A1F

SUPPORT_CHANNEL_ID = int(os.environ.get("SUPPORT_CHANNEL_ID") or 0)


def _parse_id_set(raw: str) -> set:
    ids = set()
    for tok in (raw or "").replace(",", " ").split():
        if tok.isdigit():
            ids.add(int(tok))
    return ids


def _parse_id(raw: str) -> int:
    raw = (raw or "").strip()
    return int(raw) if raw.isdigit() else 0


# IDs of the forum's category / "type" tags. Any applied tag whose ID is NOT in
# this set (and isn't the bug tag) counts as a mod tag.
SUPPORT_TYPE_TAG_IDS = _parse_id_set(os.environ.get("SUPPORT_TYPE_TAG_IDS"))
# ID of the tag that marks a bug report (0 = unset -> bug-log rule disabled).
SUPPORT_BUG_TAG_ID = _parse_id(os.environ.get("SUPPORT_BUG_TAG_ID"))

# An alphanumeric slug must follow the host, otherwise a bare mention of "mclo.gs" would count as a log link.
_MCLOGS_HOST = re.escape(
    (os.environ.get("MCLOGS_PUBLIC_BASE") or "https://mclo.gs")
    .rstrip("/")
    .split("://", 1)[-1]
)
_MCLOGS_RE = re.compile(rf"(?:mclo\.gs|{_MCLOGS_HOST})/[A-Za-z0-9]", re.IGNORECASE)

# Attachment suffixes that count as an uploaded log. Broad on purpose: in a
# support forum a .txt/.log attachment is almost always a log or crash report.
_LOG_SUFFIXES = (".log", ".log.gz", ".txt", ".txt.gz")


def is_log_attachment(filename: str) -> bool:
    """True if ``filename`` looks like an uploaded log / crash report."""
    if not filename:
        return False
    return filename.strip().lower().endswith(_LOG_SUFFIXES)


def has_mclogs_link(text: str) -> bool:
    """True if ``text`` contains an actual mclo.gs or self-hosted share link."""
    if not text:
        return False
    return bool(_MCLOGS_RE.search(text))


def classify_tags(
    applied_ids,
    type_tag_ids: set = SUPPORT_TYPE_TAG_IDS,
    bug_tag_id: int = SUPPORT_BUG_TAG_ID,
):
    """Classify a post's applied tag IDs.

    Returns ``(has_bug_tag, has_mod_tag)``. A "mod tag" is any applied tag whose
    ID is neither a configured category tag nor the bug tag.
    """
    applied = {int(i) for i in (applied_ids or [])}
    has_bug = bool(bug_tag_id) and bug_tag_id in applied
    mod_tags = applied - type_tag_ids - ({bug_tag_id} if bug_tag_id else set())
    return has_bug, bool(mod_tags)


def build_issue_lines(
    has_bug: bool,
    has_mclogs: bool,
    uploaded_log: bool,
    has_mod_tag: bool,
):
    """Return the reminder lines a post has earned (empty if it's fine)."""
    lines = []
    if has_bug and not has_mclogs and not uploaded_log:
        lines.append(
            "This post is tagged as a bug but has no logs. Attach your "
            "latest.log or crash report, or paste an https://mclo.gs link, "
            "so we can help."
        )
    if not has_mod_tag:
        lines.append(
            "🏷️ If this is about a specific mod, please add the matching "
            "**mod tag** to your post."
        )
    return lines


def register(bot) -> None:
    if not SUPPORT_CHANNEL_ID:
        log.info("SUPPORT_CHANNEL_ID not set; support auto-reply disabled.")
        return

    import discord

    async def _fetch_starter(thread):
        # In a forum post the starter message shares the thread's id. It can lag
        # the thread-create gateway event by a moment, so retry briefly.
        for _ in range(4):
            try:
                return await thread.fetch_message(thread.id)
            except discord.NotFound:
                await asyncio.sleep(1.0)
            except discord.HTTPException:
                return None
        return None

    async def on_thread_create_support(thread) -> None:
        try:
            parent = thread.parent
            if parent is None or parent.id != SUPPORT_CHANNEL_ID:
                return
            if not isinstance(parent, discord.ForumChannel):
                return

            applied_ids = [t.id for t in (getattr(thread, "applied_tags", None) or [])]
            has_bug, has_mod_tag = classify_tags(applied_ids)

            message = await _fetch_starter(thread)
            if message is None:
                # Couldn't read the starter message; still nudge on tags alone.
                content, attachments, author = "", [], thread.owner
            else:
                if message.author and message.author.bot:
                    return
                content = message.content or ""
                attachments = message.attachments
                author = message.author

            has_mclogs = has_mclogs_link(content)
            uploaded_log = any(is_log_attachment(a.filename) for a in attachments)

            lines = build_issue_lines(has_bug, has_mclogs, uploaded_log, has_mod_tag)
            if not lines:
                return

            embed = discord.Embed(
                title="📋 Post Checklist",
                description="\n\n".join(lines),
                color=EMBER_ORANGE,
            )
            embed.set_footer(text="Automated reminder • edit your post to fix these")

            mention = author.mention if author is not None else None
            allowed = (
                discord.AllowedMentions(users=[author])
                if isinstance(author, (discord.Member, discord.User))
                else discord.AllowedMentions.none()
            )
            try:
                await thread.send(content=mention, embed=embed, allowed_mentions=allowed)
            except discord.Forbidden:
                log.warning("No permission to post support reminder in thread %s", thread.id)
            except discord.HTTPException:
                log.exception("Failed to post support reminder in thread %s", thread.id)
        except Exception:
            log.exception("support auto-reply listener error")

    bot.add_listener(on_thread_create_support, "on_thread_create")
    log.info("Support auto-reply enabled for forum %s", SUPPORT_CHANNEL_ID)
