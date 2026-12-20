import json
import sqlite3
from types import SimpleNamespace

import pytest

from benchmark import reviewer_fixed_batch
from benchmark.p0_meter import BatchStopped
from benchmark.quality_budget import StageBudget


def test_fixed_batch_records_attempts_and_settles_shared_budget(tmp_path, monkeypatch):
    budget = StageBudget(tmp_path / "stage.sqlite3")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(
        create=lambda **kwargs: SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2)))))

    def fake_review(item, provider, scratch_root, *, prompt):
        provider.chat.completions.create(model="mock")
        return {"candidate_id": item["candidate_id"], "usage_complete": True, "known_tokens": 12}

    monkeypatch.setattr(reviewer_fixed_batch, "review_one", fake_review)
    output = tmp_path / "experiment"
    rows = reviewer_fixed_batch.run_batch([{"candidate_id": "case/round-1"}],
                                        ["baseline", "evidence"], client, budget, output, tmp_path)
    assert len(rows) == 2
    assert len(list(output.glob("*.started.json"))) == 2
    assert len(list(output.glob("*.result.json"))) == 2
    assert json.loads((output / "results.json").read_text(encoding="utf-8"))["results"] == rows
    with sqlite3.connect(budget.path) as db:
        assert db.execute("SELECT sum(tokens) FROM reservations").fetchone()[0] == 24
    with pytest.raises(FileExistsError):
        reviewer_fixed_batch.run_batch([{"candidate_id": "case/round-1"}], ["baseline"],
                                      client, budget, output, tmp_path)


def test_fixed_batch_keeps_started_marker_after_ambiguous_call(tmp_path, monkeypatch):
    budget = StageBudget(tmp_path / "stage.sqlite3")

    def fail(**kwargs):
        raise TimeoutError("ambiguous result")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fail)))

    def fake_review(item, provider, scratch_root, *, prompt):
        provider.chat.completions.create(model="mock")

    monkeypatch.setattr(reviewer_fixed_batch, "review_one", fake_review)
    output = tmp_path / "experiment"
    with pytest.raises(TimeoutError):
        reviewer_fixed_batch.run_batch([{"candidate_id": "case/round-1"}], ["baseline"],
                                      client, budget, output, tmp_path)
    assert len(list(output.glob("*.started.json"))) == 1
    assert not list(output.glob("*.result.json"))
    with pytest.raises(BatchStopped, match="unresolved"):
        budget.reserve("new")
