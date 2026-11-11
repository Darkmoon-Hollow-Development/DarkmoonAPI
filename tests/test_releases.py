"""Tests for the release webhook helpers.

Runnable without discord.py / pytest:  python3 tests/test_releases.py
Also works under pytest if installed.
"""

import hashlib
import hmac
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# releases.py imports discord and aiohttp at module level and uses their
# classes in type hints; stub them so the pure helpers can be tested without
# either installed.
class _Stub(types.ModuleType):
    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        return _Stub(attr)


for pkg, sub in (("discord", "app_commands"), ("aiohttp", "web")):
    try:
        __import__(f"{pkg}.{sub}")
    except ImportError:
        sys.modules[pkg] = _Stub(pkg)
        sys.modules[f"{pkg}.{sub}"] = _Stub(f"{pkg}.{sub}")
        setattr(sys.modules[pkg], sub, sys.modules[f"{pkg}.{sub}"])

from emberbot.releases import (  # noqa: E402
    _changelog_for_embed,
    _clean_source_url,
    _normalize_platforms,
    _verify_signature,
    changelog_url,
)


def test_changelog_url_github():
    assert (
        changelog_url("https://github.com/Darkmoon/EclipseGate")
        == "https://github.com/Darkmoon/EclipseGate/blob/HEAD/CHANGELOG.md"
    )


def test_changelog_url_forgejo():
    assert (
        changelog_url("https://git.example.dev/Me/Mod/")
        == "https://git.example.dev/Me/Mod/src/branch/master/CHANGELOG.md"
    )


def test_changelog_embed_has_link_and_fits():
    body = _changelog_for_embed("x" * 5000, "https://github.com/a/b")
    assert len(body) <= 4096
    assert body.endswith("(https://github.com/a/b/blob/HEAD/CHANGELOG.md)")
    assert _changelog_for_embed("", "https://github.com/a/b") == ""


def test_clean_source_url():
    assert _clean_source_url("https://github.com/a/b/") == "https://github.com/a/b"
    assert _clean_source_url("http://github.com/a/b") is None
    assert _clean_source_url("javascript:alert(1)") is None
    assert _clean_source_url("https://x.com/a) [evil](https://y") is None
    assert _clean_source_url(None) is None
    assert _clean_source_url(123) is None


def test_signature_matches_workflow_format():
    secret, body = "s3cret", b'{"mod":"x","version":"1.0.0"}'
    digest = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert _verify_signature(secret, body, "sha256=" + digest)
    assert _verify_signature(secret, body, digest)
    assert not _verify_signature(secret, body, "sha256=" + "0" * 64)
    assert not _verify_signature(secret, body + b" ", "sha256=" + digest)
    assert not _verify_signature(secret, body, None)


def test_normalize_platforms():
    assert _normalize_platforms(["Fabric 1.21.1"]) == ["Fabric 1.21.1"]
    assert _normalize_platforms([{"loader": "neoforge", "mc_version": "1.21.1"}]) == [
        "Neoforge 1.21.1"
    ]
    assert _normalize_platforms(None) == []


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok  {t.__name__}")
    print(f"{len(tests)} passed")
