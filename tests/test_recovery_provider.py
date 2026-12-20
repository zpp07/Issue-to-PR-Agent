import json
import sqlite3
from types import SimpleNamespace

import pytest

from benchmark import quality_budget
from benchmark.p0_meter import BatchStopped
from benchmark.quality_budget import StageBudget
from benchmark.recovery_provider import BoundedRecoveryProvider
from core.agent import run_agent
from core.tools import build_tool_registry


def offline_client(create):
    return SimpleNamespace(max_retries=0, base_url="https://api.deepseek.com",
                           chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_recovery_refuses_unmetered_endpoint_or_model(tmp_path):
    client = offline_client(lambda **kwargs: pytest.fail("unexpected request"))
    budget = StageBudget(tmp_path / "budget.sqlite3")
    with pytest.raises(ValueError, match="deepseek-flash"):
        BoundedRecoveryProvider(client, budget).create(model="other")
    client.base_url = "https://example.invalid"
    with pytest.raises(ValueError, match="official DeepSeek"):
        BoundedRecoveryProvider(client, budget)


class APIConnectionError(Exception):
    pass


class StatusError(Exception):
    def __init__(self, status):
        self.status_code = status


def response(name="finish", args=None, usage=True):
    call = SimpleNamespace(id="call", type="function", function=SimpleNamespace(
        name=name, arguments=json.dumps(args or {"result": "done"})))
    return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1) if usage else None,
                           choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])


@pytest.mark.parametrize("failure", [APIConnectionError(), TimeoutError(), StatusError(429), StatusError(503)])
def test_failed_attempt_is_reserved_then_inference_retries(tmp_path, failure):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise failure
        return response()

    budget = StageBudget(tmp_path / "budget.sqlite3")
    client = offline_client(create)
    provider = BoundedRecoveryProvider(client, budget, backoff=lambda seconds: None)
    provider.create(model="deepseek-flash")
    assert len(calls) == 2
    with sqlite3.connect(budget.path) as db:
        states = db.execute("SELECT state, tokens FROM reservations ORDER BY rowid").fetchall()
        error = db.execute("SELECT attempt, error_type, status_code FROM failed_attempts").fetchone()
    assert states == [("reserved_failure", 2_000_000), ("settled", 6)]
    assert error[0] == 1 and error[1] == type(failure).__name__


def test_recovery_retries_model_request_without_repeating_tool(tmp_path):
    calls = []
    effects = []

    def create(**kwargs):
        calls.append(1)
        if len(calls) == 1:
            return response("write_file", {"path": "a.py", "content": "new"})
        if len(calls) == 2:
            raise APIConnectionError()
        return response()

    budget = StageBudget(tmp_path / "budget.sqlite3")
    client = offline_client(create)
    provider = BoundedRecoveryProvider(client, budget, backoff=lambda seconds: None)
    result, _ = run_agent(provider, "system", build_tool_registry("write_file", "finish"), "task", model="deepseek-flash",
                          execute_tool=lambda name, args: effects.append((name, args)) or "ok")
    assert result == "done"
    assert len(calls) == 3
    assert [effect for effect in effects if effect[0] == "write_file"] == [
        ("write_file", {"path": "a.py", "content": "new"})
    ]


def test_unknown_usage_stops_before_tool_execution(tmp_path):
    effects = []
    client = offline_client(
        lambda **kwargs: response("write_file", {"path": "a.py", "content": "new"}, usage=False))
    budget = StageBudget(tmp_path / "budget.sqlite3")
    provider = BoundedRecoveryProvider(client, budget, backoff=lambda seconds: None)
    result, _ = run_agent(provider, "system", build_tool_registry("write_file"), "task", model="deepseek-flash",
                          execute_tool=lambda name, args: effects.append(name))
    assert result["retryable"] is False and effects == []
    with pytest.raises(BatchStopped, match="unresolved"):
        budget.reserve("another")


def test_retry_cannot_exceed_budget_or_hidden_sdk_retries(tmp_path, monkeypatch):
    monkeypatch.setattr(quality_budget, "STAGE_LIMIT", 2_000_000)
    calls = []

    def create(**kwargs):
        calls.append(1)
        raise APIConnectionError()

    budget = StageBudget(tmp_path / "budget.sqlite3")
    client = offline_client(create)
    with pytest.raises(BatchStopped):
        BoundedRecoveryProvider(client, budget, backoff=lambda seconds: None).create(model="deepseek-flash")
    assert len(calls) == 1
    client.max_retries = 2
    with pytest.raises(ValueError, match="SDK retries"):
        BoundedRecoveryProvider(client, budget)
