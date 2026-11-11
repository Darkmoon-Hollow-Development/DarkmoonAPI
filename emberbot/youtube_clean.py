"""Strip tracking parameters from YouTube links posted in chat.

Share links like ``https://youtu.be/oFx46sqo8O0?si=98rBr9_5V6rCmkNd`` carry an
``si`` attribution token (and YouTube sprinkles ``pp``/``feature``/etc. on other
forms) that can be used to correlate who shared a link with who clicked it. To
avoid that doxing/correlation vector the bot rewrites any tracker-bearing link to
its canonical ``https://www.youtube.com/watch?v=<id>`` form, preserving genuinely
useful params like the ``t`` timestamp.

The Discord bot cannot edit another user's message, so a message containing a
tracker link is deleted and reposted by the bot with a short note explaining why.

``clean_youtube_urls`` is pure (stdlib only) so it can be unit-tested without
discord.py; ``register`` lazily imports discord and wires the listener.
"""

import logging
import os
import re
from urllib.parse import parse_qsl, urlsplit

log = logging.getLogger("emberbot.youtube_clean")

YOUTUBE_STRIP_ENABLED = (
    os.environ.get("YOUTUBE_STRIP_ENABLED", "true").strip().lower()
    not in ("0", "false", "no", "off")
)

# Params kept on a cleaned link. ``v`` becomes the canonical first query param;
# the rest are appended in this order when present. Anything NOT in here is
# treated as a tracker and its presence is what triggers a rewrite.
_KEEP_ORDER = ("t", "start", "end", "list", "index")
_KEEP_SET = {"v"} | set(_KEEP_ORDER)

_YT_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}

# A bare URL token (stops at whitespace / angle brackets).
_URL_RE = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)

# Discord code regions to leave untouched: fenced ``` blocks and inline `code`.
_CODE_RE = re.compile(r"```.*?```|`[^`]*`", re.DOTALL)

# Trailing punctuation that is almost certainly sentence punctuation, not URL.
_TRAILING_RE = re.compile(r"[)\].,!?;:'\"]+$")


def _video_id(host: str, path: str, query_params) -> str:
    """Return the video id for a YouTube video URL, or '' if it isn't one."""
    if host == "youtu.be":
        return path.strip("/").split("/")[0]
    # youtube.com family
    for prefix in ("/shorts/", "/live/", "/embed/"):
        if path.startswith(prefix):
            return path[len(prefix):].strip("/").split("/")[0]
    if path == "/watch" or path == "/watch/":
        for key, val in query_params:
            if key == "v":
                return val
    return ""


def _clean_one(url: str):
    """Clean a single URL. Returns (url_out, changed)."""
    parts = urlsplit(url)
    host = parts.netloc.lower()
    if host not in _YT_HOSTS:
        return url, False

    params = parse_qsl(parts.query, keep_blank_values=True)
    vid = _video_id(host, parts.path, params)
    if not vid:
        return url, False

    # A rewrite is only warranted if at least one tracker (non-kept) param exists.
    has_tracker = any(key not in _KEEP_SET for key, _ in params)
    if not has_tracker:
        return url, False

    kept = [(k, v) for want in _KEEP_ORDER for (k, v) in params if k == want]
    cleaned = f"https://www.youtube.com/watch?v={vid}"
    for key, val in kept:
        cleaned += f"&{key}={val}"
    return cleaned, True


def clean_youtube_urls(text: str):
    """Rewrite tracker-bearing YouTube URLs in ``text`` to canonical form.

    Returns ``(new_text, changed)``. URLs inside inline or fenced code are left
    untouched, as are non-YouTube URLs and already-clean YouTube links.
    """
    if not text:
        return text, False

    code_spans = [(m.start(), m.end()) for m in _CODE_RE.finditer(text)]

    def _in_code(pos: int) -> bool:
        return any(start <= pos < end for start, end in code_spans)

    changed = False

    def _replace(match: "re.Match") -> str:
        nonlocal changed
        if _in_code(match.start()):
            return match.group(0)
        raw = match.group(0)
        trail_match = _TRAILING_RE.search(raw)
        trail = trail_match.group(0) if trail_match else ""
        core = raw[: len(raw) - len(trail)] if trail else raw
        cleaned, did = _clean_one(core)
        if did:
            changed = True
            return cleaned + trail
        return raw

    new_text = _URL_RE.sub(_replace, text)
    return new_text, changed


def register(bot) -> None:
    if not YOUTUBE_STRIP_ENABLED:
        log.info("YOUTUBE_STRIP_ENABLED is off; YouTube link cleaning disabled.")
        return

    import discord

    async def on_message_youtube(message: "discord.Message") -> None:
        # Ignore the bot itself, other bots, webhook posts, and DMs.
        if message.author.bot or message.webhook_id is not None:
            return
        if message.guild is None:
            return

        new_text, changed = clean_youtube_urls(message.content or "")
        if not changed:
            return

        author = message.author
        note = (
            f"🔒 Reposted from {author.mention} with a YouTube tracking link "
            f"removed (privacy):\n{new_text}"
        )

        try:
            await message.delete()
        except discord.Forbidden:
            # Can't delete (missing Manage Messages): at least surface the clean
            # link in a reply so the tracker isn't the only thing people copy.
            try:
                await message.reply(
                    f"🔒 Cleaned YouTube link (tracking removed):\n{new_text}",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                log.exception("Fallback reply failed for message %s", message.id)
            return
        except discord.HTTPException:
            log.exception("Failed to delete tracker-link message %s", message.id)
            return

        try:
            await message.channel.send(
                note,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException:
            log.exception("Failed to repost cleaned message for %s", message.id)

    bot.add_listener(on_message_youtube, "on_message")
    log.info("YouTube tracker-link cleaning enabled.")
