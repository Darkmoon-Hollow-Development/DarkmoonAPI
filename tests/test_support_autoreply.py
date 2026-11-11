"""Tests for the pure support forum auto-reply logic.

Runnable without discord.py / pytest:  python3 tests/test_support_autoreply.py
Also works under pytest if installed.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["MCLOGS_PUBLIC_BASE"] = "https://logs.example.com"

from emberbot.support_autoreply import (
    build_issue_lines,
    classify_tags,
    has_mclogs_link,
    is_log_attachment,
)

# Stand-in tag IDs for tests: three category tags + a bug tag; mod tags are any
# ID not in TYPE_TAGS.
BUG = 100
FEEDBACK = 101
SUGGESTION = 102
TYPE_TAGS = {BUG, FEEDBACK, SUGGESTION}
MOD_A = 200
MOD_B = 201


# --- is_log_attachment -----------------------------------------------------

def test_latest_log_is_a_log():
    assert is_log_attachment("latest.log") is True


def test_debug_log_is_a_log():
    assert is_log_attachment("debug.log") is True


def test_crash_report_txt_is_a_log():
    assert is_log_attachment("crash-2026-07-04_12.00.00-client.txt") is True


def test_gzipped_log_is_a_log():
    assert is_log_attachment("2026-07-04-1.log.gz") is True


def test_uppercase_extension_is_a_log():
    assert is_log_attachment("LATEST.LOG") is True


def test_image_is_not_a_log():
    assert is_log_attachment("screenshot.png") is False


def test_empty_filename_is_not_a_log():
    assert is_log_attachment("") is False
    assert is_log_attachment(None) is False


# --- has_mclogs_link -------------------------------------------------------

def test_real_mclogs_link_detected():
    assert has_mclogs_link("here you go https://mclo.gs/abc123XYZ thanks") is True


def test_mclogs_link_without_scheme_detected():
    assert has_mclogs_link("mclo.gs/AbC9") is True


def test_self_hosted_link_detected():
    assert has_mclogs_link("https://logs.example.com/AbC123") is True


def test_bare_self_hosted_mention_not_a_link():
    assert has_mclogs_link("check out logs.example.com sometime") is False


def test_bare_mention_of_mclogs_not_a_link():
    # No slug after the domain -> not treated as an actual log link.
    assert has_mclogs_link("i know i should use mclo.gs but i forgot") is False


def test_no_mclogs_at_all():
    assert has_mclogs_link("my game crashes on launch") is False


def test_empty_text_has_no_link():
    assert has_mclogs_link("") is False
    assert has_mclogs_link(None) is False


# --- classify_tags ---------------------------------------------------------

def test_bug_tag_and_mod_tag_present():
    has_bug, has_mod = classify_tags([BUG, MOD_A], TYPE_TAGS, BUG)
    assert has_bug is True
    assert has_mod is True


def test_bug_tag_only_no_mod_tag():
    has_bug, has_mod = classify_tags([BUG], TYPE_TAGS, BUG)
    assert has_bug is True
    assert has_mod is False


def test_feedback_only_is_not_bug_and_no_mod_tag():
    has_bug, has_mod = classify_tags([FEEDBACK], TYPE_TAGS, BUG)
    assert has_bug is False
    assert has_mod is False


def test_mod_tag_only_no_bug():
    has_bug, has_mod = classify_tags([MOD_A], TYPE_TAGS, BUG)
    assert has_bug is False
    assert has_mod is True


def test_no_tags_at_all():
    has_bug, has_mod = classify_tags([], TYPE_TAGS, BUG)
    assert has_bug is False
    assert has_mod is False


def test_multiple_mod_tags_with_bug():
    has_bug, has_mod = classify_tags([BUG, MOD_A, MOD_B], TYPE_TAGS, BUG)
    assert has_bug is True
    assert has_mod is True


def test_ids_may_arrive_as_strings():
    has_bug, has_mod = classify_tags([str(BUG), str(MOD_A)], TYPE_TAGS, BUG)
    assert has_bug is True
    assert has_mod is True


def test_bug_rule_disabled_when_bug_id_unset():
    # bug_tag_id == 0 means "no bug tag configured": never reports has_bug, and
    # the bug tag id (if it somehow appears) is not treated as a mod tag here
    # because it's still in TYPE_TAGS.
    has_bug, has_mod = classify_tags([BUG], TYPE_TAGS, 0)
    assert has_bug is False
    assert has_mod is False


# --- build_issue_lines -----------------------------------------------------

def test_clean_bug_post_has_no_issues():
    # Bug tag, has mclo.gs link, has a mod tag -> nothing to say.
    lines = build_issue_lines(has_bug=True, has_mclogs=True, uploaded_log=False, has_mod_tag=True)
    assert lines == []


def test_bug_without_logs_asks_for_mclogs():
    lines = build_issue_lines(has_bug=True, has_mclogs=False, uploaded_log=False, has_mod_tag=True)
    assert len(lines) == 1
    assert "mclo.gs" in lines[0]
    assert "tagged as a bug" in lines[0]


def test_uploaded_log_is_fine_now():
    # No nag because the mclogs module now uploads attached logs automatically.
    lines = build_issue_lines(has_bug=False, has_mclogs=False, uploaded_log=True, has_mod_tag=True)
    assert lines == []


def test_bug_post_with_uploaded_log_not_asked_for_logs():
    lines = build_issue_lines(has_bug=True, has_mclogs=False, uploaded_log=True, has_mod_tag=True)
    assert lines == []


def test_missing_mod_tag_reminder():
    lines = build_issue_lines(has_bug=False, has_mclogs=False, uploaded_log=False, has_mod_tag=False)
    assert len(lines) == 1
    assert "mod tag" in lines[0].lower()


def test_bug_without_logs_and_no_mod_tag_shows_both():
    lines = build_issue_lines(has_bug=True, has_mclogs=False, uploaded_log=False, has_mod_tag=False)
    assert len(lines) == 2
    assert any("mclo.gs" in line for line in lines)
    assert any("mod tag" in line.lower() for line in lines)


def test_fully_fine_non_bug_post_is_silent():
    lines = build_issue_lines(has_bug=False, has_mclogs=False, uploaded_log=False, has_mod_tag=True)
    assert lines == []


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
