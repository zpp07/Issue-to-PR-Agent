import ast
import json
from types import SimpleNamespace as NS

import pytest

from coder_reviewer import _decision_step
from core import quick_quality
from core.quick_oracle import assertion_warnings
from core.quick_recovery import diagnose
from core.quick_report import report


@pytest.mark.parametrize("role", ["Reviewer", "Repro", "Coder"])
def test_provider_timeout_is_unconfirmed_not_a_negative_verdict(tmp_path, role):
    def timeout(**kwargs):
        raise TimeoutError("sensitive request")

    args = NS(adaptive=True, token_limit=100000, max_calls=4, budget=1, input_rate=2,
              output_rate=2, review_model=None)
    data = dict(active_role=role, issue="test", stage="reproduction", status="preflight_failed")
    meter = quick_quality.Meter(NS(chat=NS(completions=NS(create=timeout))), args, tmp_path, data)
    with pytest.raises(quick_quality.LLMCallError):
        meter.create(messages=[], model="model")
    assert data["usage"]["unknown"] == 1 and meter.stopped
    assert data["model_error"] == dict(role=role, kind="TimeoutError", call=1)
    (tmp_path / "result.json").write_text(json.dumps(data))
    report(tmp_path)
    html = (tmp_path / "review.html").read_text(encoding="utf8")
    assert "sensitive request" not in html and "检查 repro.log" not in html
    assert "TimeoutError" in html and role + " 请求失败" in html
    if role == "Reviewer":
        assert "无有效结论" in html


def test_short_runs_leave_room_to_act_on_progress_decision():
    assert _decision_step(None) == _decision_step(15) == 8
    assert _decision_step(9) == 6
    assert _decision_step(3) is None
    for limit in range(4, 16):
        assert limit - _decision_step(limit) - 1 >= 2


def test_oracle_warnings_are_advisory_and_do_not_echo_constants():
    digits = "1234567890" * 4
    warnings = assertion_warnings(ast.parse(f"assert x == '{digits}Y' or x.endswith('Y')"))
    assert len(warnings) == 2
    assert digits not in str(warnings)
    assert not assertion_warnings(ast.parse("assert x == str(2**944) + 'Y' and x.endswith('Y')"))
    assert not assertion_warnings(ast.parse("assert x == 'ok', '12345678901234567890'"))
    assert "复现断言需人工核对" in str(diagnose(dict(repro_warnings=warnings)))


def test_generated_oracle_does_not_confuse_inputs_and_expected_values():
    digits = "1234567890" * 3
    tree = ast.parse("assert result == '123456789' + '0' * 269 + 'Y'")
    assert assertion_warnings(tree)
    assert not assertion_warnings(ast.parse(f"assert f({digits}) == 3"))
    assert not assertion_warnings(ast.parse(f"assert f(x) == '{digits}'"), issue=f"expected '{digits}'")
    assert not assertion_warnings(ast.parse("assert result == 'abc' or other.endswith('txt')"))
    assert not assertion_warnings(ast.parse("assert f(x) == 'x' * (10**50)"))


@pytest.mark.parametrize("expr", [
    "x == '1234567890123456' + '0' * 269 + 'Y'",
    "x == '123Y' or x.endswith('Y')",
])
def test_reject_only_generated_before_any_execution(tmp_path, monkeypatch, expr):
    q = quick_quality.Quality(tmp_path, {}, None, NS(image="img"), "base")
    code = f"def test_x():\n    x = f()\n    assert {expr}\n".encode()
    with pytest.raises(quick_quality.InvalidReproduction, match="断言"):
        q.freeze(tmp_path, code, generated=True)
    assert q.repro is None and not (tmp_path/"frozen.py").exists()
    assert (tmp_path/"rejected-repro.txt").read_bytes() == code
    monkeypatch.setattr(quick_quality, "candidate", lambda *args: NS(tree="tree"))
    counts = dict(cases=1, collected=1, failed=1,
                  failure=dict(phase="call", line=3, origin=True, error="AssertionError"))
    monkeypatch.setattr(q, "probe", lambda *args: dict(exit_code=1, observed_counts=counts,
                        snapshot_unchanged=True, runner_image_id="img", repro_sha256="hash"))
    q.freeze(tmp_path, code)
    assert (tmp_path/"frozen.py").read_bytes() == code
    assert q.summary["repro_warnings"]
    q.freeze(tmp_path, b"def test_x():\n    x = f()\n    assert x == str(2**944) + 'Y'", generated=True)
    assert "repro_warnings" not in q.summary


@pytest.mark.parametrize("change,exit_code", [
    ({}, 0), (dict(exit_code=1, junit=None), 1), (dict(repro_sha256="modified"), 5),
    (dict(runner_image_id="other"), 5), (dict(snapshot_unchanged=False), 5),
    (dict(junit=None), 5), (dict(junit={"cases": 2}), 5),
])
def test_coder_checks_frozen_contract_on_same_tree(tmp_path, monkeypatch, change, exit_code):
    summary = dict(repro_sha256="frozen", baseline_collected=1, test_scope="unit", test_timeout=60)
    env = NS(tests=["test_mod.py"], python="3.11", pythonpath=(".",))
    quality = quick_quality.Quality(tmp_path, summary, env, NS(image="runner"), "base")
    quality.repro = b"frozen-test"
    monkeypatch.setattr(quick_quality, "candidate", lambda *a: NS(tree="fixed", paths=("mod.py",)))
    monkeypatch.setattr("core.quick_recovery.selected_tests", lambda *a: env.tests)
    calls = []

    def verify(root, paths, sandbox, **options):
        calls.append((paths, options["expected_tree"], options.get("repro")))
        if len(calls) == 1:
            return 0, "ok", dict(junit={"collected": 1}, runner_image_id="runner")
        ev = dict(runner_image_id="runner", junit={"cases": 1}, snapshot_unchanged=True,
                  repro_sha256="frozen", exit_code=0)
        ev.update(change)
        return ev["exit_code"], "frozen log", ev

    monkeypatch.setattr(quick_quality, "verify_public", verify)
    result = quality.run_tests(tmp_path)
    assert calls == [(env.tests, "fixed", None), (["test_issue2pr_frozen.py"], "fixed", quality.repro)]
    assert result.metadata["command_exit_code"] == exit_code
    assert "frozen log" in result.content
    assert not summary["rounds"] and not (tmp_path / "repro.log").exists()
    assert quality.run_tests(tmp_path).status == "rejected" and len(calls) == 2
