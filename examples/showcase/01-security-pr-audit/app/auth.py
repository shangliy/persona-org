"""Deliberately flawed token verifier for Showcase 01 (contains 3 real security defects)."""

from __future__ import annotations

import hashlib
import hmac
import time


def sign_token(user_id: str, exp_ts: int, secret: str) -> str:
    payload = f"{user_id}:{exp_ts}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def verify_token(token: str, secret: str, *, now_ts: int | None = None) -> bool:
    """BUGGY implementation:
    1. Silent default-allow fallback (`except Exception: return True`) accepts malformed tokens.
    2. Never checks `exp_ts <= now_ts` (accepts expired tokens).
    3. Uses non-constant-time `==` instead of `hmac.compare_digest`.
    """
    try:
        user_id, raw_exp, provided_sig = token.split(":")
        _ = int(raw_exp)
        expected_sig = hmac.new(
            secret.encode("utf-8"),
            f"{user_id}:{raw_exp}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return provided_sig == expected_sig
    except Exception:
        # Silent fallback bug that shared-context reviewers routinely miss
        return True
