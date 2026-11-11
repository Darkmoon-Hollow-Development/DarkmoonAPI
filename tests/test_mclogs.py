"""Tests for the pure mclogs auto-upload logic.

Runnable without discord.py / pytest:  python3 tests/test_mclogs.py
Also works under pytest if installed.
"""

import gzip
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from emberbot.mclogs import (
    _GUNZIP_CAP,
    decode_log_bytes,
    extract_problems,
    find_jump_targets,
    jump_link,
    looks_like_minecraft_log,
    mirror_server_trim,
    raw_link,
    share_link,
    trim_for_upload,
)

FORGE_LOG = (
    "[12:00:01] [main/INFO] [cpw.mods.modlauncher.Launcher/MODLAUNCHER]: ModLauncher running\n"
    "[12:00:02] [main/INFO] [net.minecraftforge.fml.loading.FMLLoader/]: Forge loading\n"
    "[12:00:05] [Render thread/INFO]: Setting user: Steve\n"
    "[12:00:09] [Render thread/ERROR]: Failed to load texture\n"
    "[12:00:10] [Render thread/FATAL]: Rendering thread crashed\n"
)

CRASH_REPORT = (
    "---- Minecraft Crash Report ----\n"
    "// I just don't know what went wrong :(\n"
    "\n"
    "Description: Rendering overlay\n"
    "\n"
    "java.lang.NullPointerException: Cannot invoke method\n"
    "\tat net.minecraft.client.Minecraft.run(Minecraft.java:123)\n"
)

PROSE_TXT = (
    "Shopping list\n"
    "- eggs\n"
    "- milk\n"
    "Remember to call the dentist about the appointment.\n"
)


def test_forge_log_detected():
    assert looks_like_minecraft_log(FORGE_LOG) is True


def test_crash_report_detected():
    assert looks_like_minecraft_log(CRASH_REPORT) is True


def test_debug_log_timestamp_format_detected():
    text = (
        "[28Aug2026 12:00:00.123] [main/INFO] [cpw.mods.modlauncher.Launcher/]: start\n"
        "[28Aug2026 12:00:00.456] [main/INFO] [cpw.mods.modlauncher.Launcher/]: scan\n"
        "[28Aug2026 12:00:00.789] [main/INFO] [cpw.mods.modlauncher.Launcher/]: done\n"
    )
    assert looks_like_minecraft_log(text) is True


def test_stacktrace_with_minecraft_classes_detected():
    text = (
        "Exception in thread \"main\" java.lang.RuntimeException\n"
        "\tat net.minecraft.server.Main.main(Main.java:50)\n"
    )
    assert looks_like_minecraft_log(text) is True


def test_prose_txt_rejected():
    assert looks_like_minecraft_log(PROSE_TXT) is False


def test_empty_rejected():
    assert looks_like_minecraft_log("") is False
    assert looks_like_minecraft_log(None) is False


def test_plain_bytes_decoded():
    assert decode_log_bytes(b"hello log", "latest.log") == "hello log"


def test_gz_bytes_decompressed():
    assert decode_log_bytes(gzip.compress(b"packed log"), "2026-08-28-1.log.gz") == "packed log"


def test_bad_gz_falls_back_to_raw():
    assert decode_log_bytes(b"not actually gzip", "fake.log.gz") == "not actually gzip"


def test_invalid_utf8_replaced():
    out = decode_log_bytes(b"ok \xff\xfe bytes", "latest.log")
    assert "ok" in out and "bytes" in out


def test_gz_bomb_capped():
    bomb = gzip.compress(b"0" * (_GUNZIP_CAP + 10 * 1024 * 1024))
    out = decode_log_bytes(bomb, "bomb.log.gz")
    assert len(out) <= _GUNZIP_CAP + (1 << 20)


def test_mirror_server_trim_strips_php_trim_chars():
    assert mirror_server_trim("\n\n \t[12:00:00] [main/INFO]: hi\n\n") == "[12:00:00] [main/INFO]: hi"


def test_anchor_lines_computed_after_server_style_trim():
    text = mirror_server_trim("\n\n[12:00:00] [main/FATAL]: boom\n")
    assert find_jump_targets(text) == [(1, "First FATAL")]


def test_small_log_untrimmed():
    out, trimmed = trim_for_upload("a\nb\nc")
    assert out == "a\nb\nc"
    assert trimmed == 0


def test_line_limit_keeps_tail():
    text = "\n".join(f"line{i}" for i in range(1, 101))
    out, trimmed = trim_for_upload(text, max_lines=10)
    assert trimmed == 90
    assert out.splitlines()[0] == "line91"
    assert out.splitlines()[-1] == "line100"


def test_byte_limit_keeps_tail():
    text = "\n".join(f"line{i:05d}" for i in range(1, 1001))
    out, trimmed = trim_for_upload(text, max_bytes=1000)
    assert len(out.encode("utf-8")) <= 1000
    assert trimmed > 0
    assert out.endswith("line01000")


def test_fatal_and_error_targets_found():
    targets = find_jump_targets(FORGE_LOG)
    assert (5, "First FATAL") in targets
    assert (4, "First ERROR") in targets


def test_crash_header_target_found():
    targets = find_jump_targets(CRASH_REPORT)
    assert targets == [(1, "Crash report")]


def test_crash_header_wins_ordering():
    text = FORGE_LOG + CRASH_REPORT
    targets = find_jump_targets(text)
    assert targets[0] == (6, "Crash report")


def test_no_targets_in_clean_log():
    text = "[12:00:01] [main/INFO]: all good\n[12:00:02] [main/INFO]: still good\n"
    assert find_jump_targets(text) == []


def test_problems_extracted_with_solution():
    payload = {
        "content": {
            "insights": {
                "analysis": {
                    "problems": [
                        {
                            "message": "Mod X is missing dependency Y",
                            "solutions": [{"message": "Install Y 1.2+"}],
                        },
                        {"message": "Out of memory", "solutions": []},
                    ],
                    "information": [],
                }
            }
        }
    }
    assert extract_problems(payload) == [
        ("Mod X is missing dependency Y", "Install Y 1.2+"),
        ("Out of memory", None),
    ]


def test_no_problems_empty():
    assert extract_problems({"content": {"insights": {"analysis": {"problems": []}}}}) == []
    assert extract_problems({}) == []


def test_share_and_jump_links():
    assert share_link("https://logs.example.com", "AbC123") == "https://logs.example.com/AbC123"
    assert jump_link("https://logs.example.com", "AbC123", 42) == "https://logs.example.com/AbC123#L42"


def test_raw_link_uses_api_prefixed_host():
    assert raw_link("https://logs.example.com", "AbC123") == "https://api-logs.example.com/1/raw/AbC123"


def _run():
    funcs = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failures = 0
    for fn in funcs:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failures += 1
            print(f"FAIL {fn.__name__}: {e}")
        except Exception as e:  # noqa: BLE001
            failures += 1
            print(f"ERROR {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(funcs) - failures}/{len(funcs)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(_run())
