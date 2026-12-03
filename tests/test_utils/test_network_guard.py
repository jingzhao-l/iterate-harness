"""Outbound HTTP target validation (SSRF guard).

These pin syntax rejection and the private-address block. The hostname guard
in ``ensure_public_http_url`` is a hard error rather than an assertion so it
survives ``python -O``; the reachable contract is that any unparsable target
is rejected before a request is built.
"""

from __future__ import annotations

import pytest

from iterate_harness.utils.network_guard import (
    NetworkGuardError,
    ensure_public_http_url,
    validate_http_url,
)


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/file",
        "file:///etc/passwd",
        "http:///missing-host",
        "https://user:pass@example.com/",
    ],
)
def test_validate_rejects_unsafe_syntax(url: str) -> None:
    with pytest.raises(NetworkGuardError):
        validate_http_url(url)


def test_validate_accepts_plain_public_http_url() -> None:
    validate_http_url("https://example.com/path?q=1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://10.0.0.1/",
        "http://192.168.1.10/admin",
    ],
)
async def test_private_and_loopback_targets_are_blocked(url: str) -> None:
    with pytest.raises(NetworkGuardError, match="non-public address"):
        await ensure_public_http_url(url)
