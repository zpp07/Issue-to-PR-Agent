import pytest

from benchmark import quality_budget
from benchmark.p0_meter import BatchStopped


def test_stage_budget_reserves_and_settles_across_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(quality_budget, "STAGE_LIMIT", 10)
    first = quality_budget.StageBudget(tmp_path / "usage.sqlite3")
    second = quality_budget.StageBudget(first.path)
    first.reserve("call-1", 8)
    with pytest.raises(BatchStopped):
        second.reserve("concurrent", 1)
    first.settle("call-1", 5)
    with pytest.raises(BatchStopped):
        second.reserve("over-limit", 6)
    second.reserve("call-2", 5)
    second.settle("call-2", 5)
    with pytest.raises(BatchStopped):
        first.reserve("exhausted", 1)


def test_stage_budget_overrun_is_durable_and_stops_next_call(tmp_path):
    first = quality_budget.StageBudget(tmp_path / "usage.sqlite3")
    first.reserve("call-1", 5)
    with pytest.raises(BatchStopped, match="above the reserved"):
        first.settle("call-1", 6)
    second = quality_budget.StageBudget(first.path)
    with pytest.raises(BatchStopped, match="unresolved"):
        second.reserve("call-2", 1)


def test_unknown_provider_usage_blocks_subsequent_dispatch(tmp_path):
    from types import SimpleNamespace

    dispatched = []

    def timeout(**kwargs):
        dispatched.append(kwargs)
        raise TimeoutError("mock timeout")

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=timeout)))
    budget = quality_budget.StageBudget(tmp_path / "usage.sqlite3")
    provider = quality_budget.StageMeteredProvider(client, budget)
    with pytest.raises(TimeoutError):
        provider.create(model="offline-example")
    with pytest.raises(BatchStopped, match="unresolved"):
        provider.create(model="offline-example")
    assert dispatched == [{"model": "offline-example"}]


@pytest.mark.parametrize("usage", [None, {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 99}])
def test_unusable_provider_usage_keeps_reservation(tmp_path, usage):
    from types import SimpleNamespace

    response = SimpleNamespace(usage=SimpleNamespace(**usage) if usage else None)
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        return response

    budget = quality_budget.StageBudget(tmp_path / "stage.sqlite3")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    provider = quality_budget.StageMeteredProvider(client, budget)
    assert provider.create(model="offline-example") is response
    with pytest.raises(BatchStopped, match="unresolved"):
        provider.create(model="offline-example")
    assert len(calls) == 1


def test_provider_usage_is_reconciled_to_actual_tokens(tmp_path):
    from contextlib import closing
    from types import SimpleNamespace

    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=100, completion_tokens=7))
    budget = quality_budget.StageBudget(tmp_path / "stage.sqlite3")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: response)))
    provider = quality_budget.StageMeteredProvider(client, budget)
    assert provider.create(model="offline-example") is response
    assert provider.create(model="offline-example") is response
    with closing(budget.connect()) as db:
        assert db.execute("SELECT tokens, state FROM reservations").fetchall() == [(107, "settled")] * 2


def test_reviewer_variant_routes_provider_through_supplied_stage_ledger(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from benchmark import formal_reviewer_off, product_runner

    dispatched = []
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=2))

    def create(**kwargs):
        dispatched.append(kwargs)
        return response

    base = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    factory = lambda: base
    monkeypatch.setattr(product_runner, "make_client", factory)
    monkeypatch.setattr(product_runner, "protocol", lambda _: {"arm": "A", "model": "example"})
    budget = quality_budget.StageBudget(tmp_path / "usage.sqlite3")
    with formal_reviewer_off.experiment_runtime():
        with pytest.raises(RuntimeError, match="shared stage ledger"):
            product_runner.make_client()
    with formal_reviewer_off.experiment_runtime(budget):
        assert product_runner.protocol(None)["arm"] == "reviewer_off"
        provider = product_runner.make_client()
        assert provider.chat.completions.create(model="example") is response
        budget.reserve("unresolved")
        with pytest.raises(BatchStopped):
            provider.chat.completions.create(model="example")
    assert product_runner.make_client is factory
    assert product_runner.protocol(None)["arm"] == "A"
    assert dispatched == [{"model": "example"}]


def test_baseline_and_reviewer_off_share_budget_without_changing_baseline_protocol(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from benchmark import formal_reviewer_off, product_runner

    monkeypatch.setattr(quality_budget, "STAGE_LIMIT", quality_budget.REQUEST_RESERVE + 10)
    response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=6, completion_tokens=5))
    dispatched = []

    def create(**kwargs):
        dispatched.append(kwargs)
        return response

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(product_runner, "make_client", lambda: client)
    original = lambda _: {"arm": "A", "model": "test"}
    monkeypatch.setattr(product_runner, "protocol", original)
    path = tmp_path / "shared.sqlite3"
    with quality_budget.metered_product_runtime(product_runner, quality_budget.StageBudget(path)):
        assert product_runner.protocol is original
        assert product_runner.make_client().chat.completions.create(model="test") is response
    with formal_reviewer_off.experiment_runtime(quality_budget.StageBudget(path)):
        with pytest.raises(BatchStopped, match="budget"):
            product_runner.make_client().chat.completions.create(model="test")
    assert dispatched == [{"model": "test"}]

def test_terminal_timeout_retains_whole_bound_without_blocking_new_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(quality_budget, "STAGE_LIMIT", quality_budget.REQUEST_RESERVE + 5)
    budget = quality_budget.StageBudget(tmp_path / "stage.sqlite3")
    budget.reserve("timeout")
    budget.retain_terminal_timeout("timeout", "a" * 64)
    with pytest.raises(BatchStopped):
        budget.reserve("too-large", 6)
    budget.reserve("next", 5)
    with pytest.raises(BatchStopped):
        budget.settle("timeout", 0)
