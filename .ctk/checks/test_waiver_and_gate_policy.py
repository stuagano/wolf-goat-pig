"""Policy tests for PR-scoped waivers and the hardened Stop gate."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("yaml")

from caps.freshness import waiver_active, waiver_scope_valid  # noqa: E402
from caps.gate import decide  # noqa: E402
from caps.ledger import LedgerEntry  # noqa: E402


def test_waiver_requires_reason_and_scope():
    assert waiver_scope_valid({"reason": "", "until": "2099-01-01T00:00:00+00:00"}) is False
    assert waiver_scope_valid({"reason": "ok", "until": "2099-01-01T00:00:00+00:00"}) is False
    assert (
        waiver_scope_valid(
            {
                "reason": "flaky third-party",
                "until": "2099-01-01T00:00:00+00:00",
                "sha": "deadbeef",
                "branch": "cursor/x",
            },
            root=None,
        )
        is False
    )  # sha/branch won't match this env without overrides


def test_waiver_active_matches_env(monkeypatch, tmp_path):
    for key in ("GITHUB_SHA", "GITHUB_HEAD_REF", "GITHUB_REF_NAME", "VERIFY_SHA", "VERIFY_BRANCH"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CAPS_WAIVER_SHA", "abc123")
    monkeypatch.setenv("CAPS_WAIVER_BRANCH", "cursor/agent-verify-gate-a8c7")
    until = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    entry = LedgerEntry(
        result="waived",
        at=datetime.now(UTC).isoformat(),
        tier="cheap",
        waiver={
            "reason": "third-party outage",
            "until": until,
            "sha": "abc123",
            "branch": "cursor/agent-verify-gate-a8c7",
        },
    )
    assert waiver_active(entry, datetime.now(UTC), tmp_path) is True

    # Different SHA but same branch → still active (PR-scoped OR)
    monkeypatch.setenv("CAPS_WAIVER_SHA", "other")
    assert waiver_active(entry, datetime.now(UTC), tmp_path) is True

    # Different SHA and branch → inactive
    monkeypatch.setenv("CAPS_WAIVER_BRANCH", "other-branch")
    assert waiver_active(entry, datetime.now(UTC), tmp_path) is False


def test_stop_hook_still_blocks_when_stop_hook_active(tmp_path, monkeypatch):
    """Regression: allow-after-one-block must not bypass a still-failing ledger."""
    # Minimal project with a never-proven cheap cap.
    (tmp_path / "capabilities.yaml").write_text(
        "capabilities:\n"
        "  - id: demo-cap\n"
        "    description: demo\n"
        "    given: x\n"
        "    when: y\n"
        "    then: z\n"
        "    tier: cheap\n"
        "    deps: []\n"
        "    check:\n"
        "      shell: 'true'\n"
    )
    (tmp_path / ".ctk").mkdir()
    (tmp_path / ".ctk" / "ledger.json").write_text("{}\n")
    monkeypatch.chdir(tmp_path)
    decision = decide(
        {"cwd": str(tmp_path), "stop_hook_active": True},
        datetime.now(UTC),
    )
    assert decision.block is True
    assert "demo-cap" in (decision.reason or "")


def test_live_caps_do_not_block_stop_hook(tmp_path, monkeypatch):
    (tmp_path / "capabilities.yaml").write_text(
        "capabilities:\n"
        "  - id: live-demo\n"
        "    description: demo\n"
        "    given: x\n"
        "    when: y\n"
        "    then: z\n"
        "    tier: live\n"
        "    deps: []\n"
        "    check:\n"
        "      shell: 'false'\n"
    )
    (tmp_path / ".ctk").mkdir()
    (tmp_path / ".ctk" / "ledger.json").write_text("{}\n")
    monkeypatch.chdir(tmp_path)
    decision = decide({"cwd": str(tmp_path)}, datetime.now(UTC))
    assert decision.block is False
    assert decision.note and "live-demo" in decision.note
