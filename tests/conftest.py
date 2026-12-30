"""Keep local GitHub account preferences out of deterministic tests."""
import pytest


@pytest.fixture(autouse=True)
def isolated_reader(monkeypatch, tmp_path):
    from core import quick_auth
    monkeypatch.setattr(quick_auth, "preference", lambda: tmp_path / "reader-preference")
    monkeypatch.delenv("ISSUE2PR_SESSION_READER", raising=False)
