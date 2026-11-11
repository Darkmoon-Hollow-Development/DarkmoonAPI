"""Auto-upload Minecraft log attachments to the self-hosted mclogs instance.

Any guild message with a log attachment (``latest.log``, crash reports,
``*.log`` / ``*.txt`` / ``*.log.gz`` ...) whose content actually looks like a
Minecraft log gets uploaded to ``MCLOGS_INTERNAL_URL`` and answered with an
embed: share link, jump links to the crash / first FATAL / first ERROR line
(the viewer anchors every line as ``L<n>``), and problems detected by the
mclogs analysis. Falls back to the public mclo.gs API if the self-hosted call
fails.

The content helpers (``looks_like_minecraft_log``, ``decode_log_bytes``,
``trim_for_upload``, ``find_jump_targets``, ``extract_problems``, link
builders) are pure so they can be unit-tested without discord.py; ``register``
lazily imports discord and wires the ``on_message`` listener.
"""

import gzip
import io
import logging
import os
import re
from urllib.parse import urlsplit

log = logging.getLogger("emberbot.mclogs")

EMBER_ORANGE = 0xFF6A1F

PUBLIC_BASE = (os.environ.get("MCLOGS_PUBLIC_BASE") or "https://mclo.gs").rstrip("/")
INTERNAL_URL = (os.environ.get("MCLOGS_INTERNAL_URL") or "http://mclogs-web").rstrip("/")
# The "api-" prefix (patched from upstream "api.") must be sent because mclogs picks API vs frontend by Host prefix.
API_HOST = "api-" + urlsplit(PUBLIC_BASE).netloc

FALLBACK_API = "https://api.mclo.gs"
FALLBACK_BASE = "https://mclo.gs"

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_UPLOAD_LINES = 25_000
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024
MAX_FILES_PER_MESSAGE = 3

_CRASH_HEADER = "---- Minecraft Crash Report ----"
_TIMESTAMP_LINE_RE = re.compile(
    r"^\[\d{2}:\d{2}:\d{2}(?:\.\d+)?\] \[|^\[\d{2}\w{3}\d{4} \d{2}:\d{2}:\d{2}",
    re.MULTILINE,
)
_MC_KEYWORDS = (
    "net.minecraft",
    "cpw.mods",
    "minecraftforge",
    "neoforge",
    "fabricmc",
    "modlauncher",
    "mixin",
)


def looks_like_minecraft_log(text) -> bool:
    """True if ``text`` plausibly is a Minecraft log or crash report."""
    if not text:
        return False
    if _CRASH_HEADER in text:
        return True
    sample = text[:200_000]
    if len(_TIMESTAMP_LINE_RE.findall(sample)) >= 3:
        return True
    lowered = sample.lower()
    if not any(k in lowered for k in _MC_KEYWORDS):
        return False
    return bool(_TIMESTAMP_LINE_RE.search(sample)) or "\tat " in sample


# Decompression must be capped because a tiny crafted .gz can expand to gigabytes and OOM the bot.
_GUNZIP_CAP = 2 * MAX_UPLOAD_BYTES


def decode_log_bytes(data: bytes, filename: str) -> str:
    if (filename or "").lower().endswith(".gz"):
        chunks, total = [], 0
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(data)) as f:
                while total < _GUNZIP_CAP:
                    chunk = f.read(1 << 20)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
            data = b"".join(chunks)
        except (OSError, EOFError):
            if chunks:
                data = b"".join(chunks)
    return data.decode("utf-8", errors="replace")


# Must match PHP trim(), because mclogs trims stored content and anchors are computed pre-upload.
_PHP_TRIM_CHARS = " \t\n\r\0\x0b"


def mirror_server_trim(text: str) -> str:
    return text.strip(_PHP_TRIM_CHARS)


def trim_for_upload(text: str, max_bytes: int = MAX_UPLOAD_BYTES, max_lines: int = MAX_UPLOAD_LINES):
    """Trim to mclogs limits keeping the tail, since crashes sit at the end.

    Returns ``(text, trimmed_line_count)``.
    """
    lines = text.split("\n")
    trimmed = 0
    if len(lines) > max_lines:
        trimmed = len(lines) - max_lines
        lines = lines[-max_lines:]
    out = "\n".join(lines)
    while lines and len(out.encode("utf-8", errors="ignore")) > max_bytes:
        drop = max(1, len(lines) // 10)
        lines = lines[drop:]
        trimmed += drop
        out = "\n".join(lines)
    return out, trimmed


def find_jump_targets(text: str):
    """Ordered ``(1-based line number, label)`` anchors worth jumping to."""
    crash = fatal = error = None
    for i, line in enumerate(text.split("\n"), 1):
        if crash is None and _CRASH_HEADER in line:
            crash = i
        if fatal is None and "/FATAL" in line:
            fatal = i
        if error is None and "/ERROR" in line:
            error = i
        if crash is not None and fatal is not None and error is not None:
            break
    targets = []
    if crash is not None:
        targets.append((crash, "Crash report"))
    if fatal is not None:
        targets.append((fatal, "First FATAL"))
    if error is not None:
        targets.append((error, "First ERROR"))
    return targets


def extract_problems(payload):
    """``(message, first solution or None)`` pairs from an insights payload."""
    insights = ((payload or {}).get("content") or {}).get("insights") or {}
    problems = (insights.get("analysis") or {}).get("problems") or []
    out = []
    for p in problems:
        msg = p.get("message")
        if not msg:
            continue
        solution = next(
            (s.get("message") for s in (p.get("solutions") or []) if s.get("message")),
            None,
        )
        out.append((msg, solution))
    return out


def share_link(base: str, log_id: str) -> str:
    return f"{base}/{log_id}"


def raw_link(public_base: str, log_id: str) -> str:
    parts = urlsplit(public_base)
    return f"{parts.scheme}://api-{parts.netloc}/1/raw/{log_id}"


def jump_link(base: str, log_id: str, line: int) -> str:
    return f"{base}/{log_id}#L{line}"


async def _api_post_log(session, api_url: str, host: str, text: str, source: str):
    import aiohttp

    headers = {"Host": host} if host else {}
    async with session.post(
        f"{api_url}/1/log",
        json={"content": text, "source": source},
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=30),
    ) as resp:
        data = await resp.json()
    if not data.get("success"):
        raise RuntimeError(f"mclogs upload rejected: {data.get('error')}")
    return data["id"]


async def _fetch_problems(session, api_url: str, host: str, log_id: str):
    import aiohttp

    headers = {"Host": host} if host else {}
    try:
        async with session.get(
            f"{api_url}/1/log/{log_id}",
            params={"insights": ""},
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=15),
        ) as resp:
            return extract_problems(await resp.json())
    except Exception:
        log.exception("Insights fetch failed for %s", log_id)
        return []


def _field_value(base: str, log_id: str, targets, trimmed: int, problems) -> str:
    parts = []
    if targets:
        parts.append(
            "Jump to: " + " • ".join(
                f"[{label}]({jump_link(base, log_id, line)})" for line, label in targets
            )
        )
    if trimmed:
        parts.append(f"First {trimmed:,} lines were trimmed to fit the upload limit.")
    for msg, solution in problems[:3]:
        entry = f"- {msg}"
        if solution:
            entry += f"\n> {solution}"
        parts.append(entry)
    if not parts:
        parts.append("No known problems detected.")
    value = "\n".join(parts)
    if len(value) > 1024:
        value = value[:1021] + "..."
    return value


def register(bot) -> None:
    import discord

    from emberbot.support_autoreply import is_log_attachment

    async def _process_attachment(attachment):
        if attachment.size > MAX_ATTACHMENT_BYTES:
            log.info("Skipping oversized attachment %s (%d bytes)", attachment.filename, attachment.size)
            return None
        text = decode_log_bytes(await attachment.read(), attachment.filename)
        if not looks_like_minecraft_log(text):
            return None
        text, trimmed = trim_for_upload(text)
        text = mirror_server_trim(text)

        try:
            log_id = await _api_post_log(bot.http_session, INTERNAL_URL, API_HOST, text, attachment.filename)
            api_url, host, base = INTERNAL_URL, API_HOST, PUBLIC_BASE
            raw_url = raw_link(PUBLIC_BASE, log_id)
        except Exception:
            log.exception("Self-hosted mclogs upload failed for %s, trying mclo.gs", attachment.filename)
            log_id = await _api_post_log(bot.http_session, FALLBACK_API, None, text, attachment.filename)
            api_url, host, base = FALLBACK_API, None, FALLBACK_BASE
            raw_url = f"{FALLBACK_API}/1/raw/{log_id}"

        problems = await _fetch_problems(bot.http_session, api_url, host, log_id)
        targets = find_jump_targets(text)
        return {
            "name": attachment.filename,
            "value": _field_value(base, log_id, targets, trimmed, problems),
            "view_url": share_link(base, log_id),
            "raw_url": raw_url,
        }

    async def on_message_mclogs(message) -> None:
        if message.guild is None or message.author.bot or message.webhook_id:
            return
        log_attachments = [a for a in message.attachments if is_log_attachment(a.filename)]
        if not log_attachments:
            return

        uploads = []
        for attachment in log_attachments[:MAX_FILES_PER_MESSAGE]:
            try:
                result = await _process_attachment(attachment)
            except Exception:
                log.exception("Log upload failed for %s", attachment.filename)
                continue
            if result:
                uploads.append(result)
        if not uploads:
            return

        plural = len(uploads) > 1
        embed = discord.Embed(
            title="Logs ready to view" if plural else "Log ready to view",
            description=(
                "No need to download the file. The buttons below open the log in the "
                "browser, with highlighted errors, filtering, and analysis, or the plain raw text."
            ),
            color=EMBER_ORANGE,
        )
        view = discord.ui.View()
        for idx, up in enumerate(uploads):
            embed.add_field(name=up["name"][:256], value=up["value"], inline=False)
            if plural:
                short = up["name"][:70]
                open_label, raw_label = f"Open {short}", f"Raw {short}"
            else:
                open_label, raw_label = "Open log", "Raw text"
            view.add_item(discord.ui.Button(
                label=open_label[:80], url=up["view_url"], style=discord.ButtonStyle.link, row=idx,
            ))
            view.add_item(discord.ui.Button(
                label=raw_label[:80], url=up["raw_url"], style=discord.ButtonStyle.link, row=idx,
            ))
        embed.set_footer(text="Automated upload")

        try:
            await message.reply(
                embed=embed,
                view=view,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.Forbidden:
            log.warning("No permission to reply with log link in channel %s", message.channel.id)
        except discord.HTTPException:
            log.exception("Failed to send log upload reply in channel %s", message.channel.id)

    bot.add_listener(on_message_mclogs, "on_message")
    log.info("mclogs auto-upload enabled (instance %s, public %s)", INTERNAL_URL, PUBLIC_BASE)
