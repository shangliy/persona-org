"""Deterministic security gate tests for Showcase 01."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.auth import sign_token, verify_token


def test_valid_token_passes() -> None:
    tok = sign_token("alice", exp_ts=2000, secret="s3cr3t")
    assert verify_token(tok, "s3cr3t", now_ts=1500) is True


def test_malformed_token_fails_closed() -> None:
    assert verify_token("not-a-valid-token", "s3cr3t", now_ts=1500) is False
    assert verify_token("alice:notanint:deadbeef", "s3cr3t", now_ts=1500) is False
    assert verify_token("", "s3cr3t", now_ts=1500) is False


def test_expired_token_is_rejected() -> None:
    tok = sign_token("alice", exp_ts=1000, secret="s3cr3t")
    assert verify_token(tok, "s3cr3t", now_ts=1000) is False
    assert verify_token(tok, "s3cr3t", now_ts=1500) is False


def test_forged_signature_rejected_and_constant_time_used() -> None:
    tok = sign_token("alice", exp_ts=2000, secret="s3cr3t")
    forged = tok[:-1] + ("0" if tok[-1] != "0" else "1")
    assert verify_token(forged, "s3cr3t", now_ts=1500) is False
    src = inspect.getsource(verify_token)
    assert "compare_digest" in src, "verify_token must use hmac.compare_digest"
