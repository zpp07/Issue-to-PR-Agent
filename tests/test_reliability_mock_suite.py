"""Offline fault injection for current stop behavior and budget boundaries."""
import json
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
from types import SimpleNamespace

import pytest

from benchmark.p0_meter import BatchStopped
from benchmark.quality_budget import StageBudget, StageMeteredProvider
from core.agent import run_agent
from core.client import LLMCallError, StdlibOpenAI
from core.policy import CommandLevel, CommandPolicy
from core.tools import build_tool_registry
from issue_to_pr import _validate_plan


class APITimeoutError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class ProviderError(Exception):
    def __init__(self, status_code):
        self.status_code = status_code
        super().__init__(f"mock status {status_code}")


@pytest.mark.parametrize("failure", [APITimeoutError(), APIConnectionError(), ProviderError(429), ProviderError(503)])
def test_failure_after_tool_does_not_replay_tool(failure):
    calls = []
    effects = []

    def create(**kwargs):
        calls.append(kwargs)
        if len(calls) > 1:
            raise failure
        tool_call = SimpleNamespace(id="write-1", type="function", function=SimpleNamespace(
            name="write_file", arguments=json.dumps({"path": "candidate.py", "content": "fixed"})
        ))
        message = SimpleNamespace(content=None, tool_calls=[tool_call])
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1),
                               choices=[SimpleNamespace(message=message)])

    def execute(name, args):
        effects.append((name, args))
        return "written"

    trace = []
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    result, _ = run_agent(client, "system", build_tool_registry("write_file"), "task",
                          execute_tool=execute, trace=trace)
    assert result["retryable"] is True
    assert len(calls) == 2
    assert effects == [("write_file", {"path": "candidate.py", "content": "fixed"})]
    assert trace[-1]["action"] == "llm_error"


@pytest.mark.parametrize("failure", [APITimeoutError(), APIConnectionError(), ProviderError(429), ProviderError(503)])
def test_unknown_usage_reservation_blocks_second_request(tmp_path, failure):
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        raise failure

    budget = StageBudget(tmp_path / "budget.sqlite3")
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    provider = StageMeteredProvider(client, budget)
    with pytest.raises(type(failure)):
        provider.create(model="mock")
    with pytest.raises(BatchStopped, match="unresolved"):
        provider.create(model="mock")
    assert len(calls) == 1


@pytest.mark.parametrize("command", [
    ["python", "-m", "pytest"],
    ["python", "-m", "pytest", "-q"],
])
def test_existing_fixed_pytest_commands_are_allowed(command):
    assert CommandPolicy().evaluate(command).level == CommandLevel.ALLOW


@pytest.mark.parametrize("command", [
    ["python", "-m", "pytest", "-q", "tests/test_example.py"],
    ["python", "-m", "pytest", "-q", "../outside/test_example.py"],
    ["python", "-m", "pytest", "-q", ";", "curl", "example.com"],
    ["python", "-m", "pytest", "-p", "malicious_plugin"],
])
def test_extended_pytest_commands_are_currently_rejected(command):
    assert CommandPolicy().evaluate(command).level == CommandLevel.DENY


@pytest.mark.parametrize("path", [
    "src/pymap3d/tests/test_rhumb.py",
    "tests/test_default_extension.py",
    "tests/test_io.py",
])
def test_historical_planner_file_selector_is_rejected_before_execution(path):
    plan = {
        "goal": "fix", "affected_files": ["example.py"], "steps": ["repair"],
        "risks": [], "allowed_commands": [["python", "-m", "pytest", "-q", path]],
    }
    with pytest.raises(ValueError, match="Planner"):
        _validate_plan(plan)
    plan["allowed_commands"] = [["python", "-m", "pytest", "-q"]]
    assert _validate_plan(plan) == plan


def test_planner_receives_rejection_and_resubmits_within_step_limit():
    rejected = {"goal": "fix", "affected_files": ["a.py"], "steps": ["fix"], "risks": [],
                "allowed_commands": [["python", "-m", "pytest", "-q", "tests/test_a.py"]]}
    accepted = dict(rejected, allowed_commands=[["python", "-m", "pytest", "-q"]])
    requests = []

    def create(**kwargs):
        requests.append(list(kwargs["messages"]))
        plan = rejected if len(requests) == 1 else accepted
        call = SimpleNamespace(id=f"plan-{len(requests)}", type="function", function=SimpleNamespace(
            name="plan_finish", arguments=json.dumps(plan)))
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    trace = []
    result, usage = run_agent(client, "system", build_tool_registry("plan_finish"), "task",
                              execute_tool=lambda name, args: "accepted", trace=trace,
                              validate_plan_finish=_validate_plan, max_steps=2)
    assert result == accepted
    assert usage.total_tokens == 12
    assert len(requests) == 2
    assert any(message.get("role") == "tool" and "拒绝计划" in message["content"]
               for message in requests[1] if isinstance(message, dict))
    assert trace[0]["status"] == "rejected"


def test_planner_invalid_plan_stops_at_step_limit():
    plan = {"goal": "fix", "affected_files": ["a.py"], "steps": ["fix"], "risks": [],
            "allowed_commands": [["python", "-m", "pytest", "-q", "../outside.py"]]}
    calls = []

    def create(**kwargs):
        calls.append(1)
        call = SimpleNamespace(id=str(len(calls)), type="function", function=SimpleNamespace(
            name="plan_finish", arguments=json.dumps(plan)))
        return SimpleNamespace(usage=SimpleNamespace(prompt_tokens=5, completion_tokens=1),
                               choices=[SimpleNamespace(message=SimpleNamespace(content=None, tool_calls=[call]))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    state = {}
    result, _ = run_agent(client, "system", build_tool_registry("plan_finish"), "task",
                          execute_tool=lambda name, args: "accepted", run_state=state,
                          validate_plan_finish=_validate_plan, max_steps=2)
    assert len(calls) == 2
    assert state["exit_reason"] == "max_steps_no_patch"
    assert result["result"] == "达到最大步数，未完成"


@contextmanager
def mock_provider(mode):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            if mode == "disconnect":
                self.connection.shutdown(2)
                self.connection.close()
                return
            if mode == "slow":
                time.sleep(0.2)
                return
            self.send_response(mode)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.mark.parametrize(("mode", "retryable"), [
    (401, False), (429, True), (503, True), ("disconnect", True), ("slow", True),
])
def test_local_http_fault_keeps_reservation_and_classifies_error(tmp_path, mode, retryable):
    with mock_provider(mode) as (url, requests):
        client = StdlibOpenAI(api_key="offline-test", base_url=url, timeout=0.05)
        budget = StageBudget(tmp_path / "budget.sqlite3")
        provider = StageMeteredProvider(client, budget)
        with pytest.raises(LLMCallError) as error:
            provider.create(model="mock", messages=[{"role": "user", "content": "test"}])
        assert error.value.retryable is retryable
        with pytest.raises(BatchStopped, match="unresolved"):
            provider.create(model="mock", messages=[{"role": "user", "content": "test"}])
        assert requests == ["/v1/chat/completions"]
