import json
from types import SimpleNamespace as NS
from pathlib import Path

import pytest

from core import quick_cli as cli
from core.quick_quality import Meter, Quality, compact
from core.client import LLMCallError
from core.sandbox import SandboxResult


def test_cost_guard_and_missing_usage(tmp_path):
    calls = []
    def request(**kwargs):
        calls.append(kwargs)
        return NS(usage=None)
    provider = NS(chat=NS(completions=NS(create=request)))
    args = NS(adaptive=True, token_limit=10000, max_calls=2, budget=1,
              input_rate=2, output_rate=8, review_model="other")
    meter = Meter(provider, args, tmp_path, {})
    with pytest.raises(LLMCallError):
        meter.create(messages=[], model="test", tools=[{"function":{"name":"review_finish"}}])
    with pytest.raises(LLMCallError):
        meter.create(messages=[], model="test")
    assert len(calls) == meter.stats["unknown"] == 1
    assert calls[0]["model"] == "other"
    args.token_limit = 32
    with pytest.raises(LLMCallError):
        Meter(provider, args, tmp_path, {}).create(messages=[], model="test")
    assert len(calls) == 1


def test_context_tail():
    original = [dict(role="tool", content="X"*3000, tool_call_id=i) for i in range(8)]
    smaller = compact(original)
    assert smaller[-5:] == original[-5:]
    assert len(smaller[0]["content"]) < 1200 and len(original[0]["content"]) == 3000
    assert [m["tool_call_id"] for m in smaller] == list(range(8))


def test_coverage_guard(tmp_path):
    q = Quality(tmp_path, {"baseline_collected": 621}, None, None, "base")
    code, _ = q.checkpoint(None, NS(diff="test",tree="tree"), 0, "", {"junit":{"collected":5}})
    assert code == 5
    assert (tmp_path / "round-1/unapproved.diff").read_text() == "test"


def test_batch_resume_does_not_retry(tmp_path, monkeypatch):
    rows = [dict(number=i, title="sample", body="test", state="open", repository="a/b",
                 html_url=f"https://github.com/a/b/issues/{i}") for i in (1, 2)]
    source = tmp_path / "data.json"
    source.write_text(json.dumps(rows))
    seen = []
    def run(args, output):
        output.mkdir()
        seen.append(args.issue["number"])
        (output / "result.json").write_text(json.dumps({"status":"collection_passed"}))
    monkeypatch.setattr(cli, "run_one", run)
    assert cli.main(["batch","a/b","--from-json",str(source),"--output",str(tmp_path),"--check"]) == 0
    batch, = tmp_path.glob("batch-*")
    assert cli.main(["resume",str(batch)]) == 0
    assert seen == [1,2]
    assert (batch / "review.md").is_file()


def test_frozen_reproduction(tmp_path):
    from core.candidate import candidate, git_run
    from core.quick_environment import Environment
    from core.verification import verify_public
    root = tmp_path / "src"
    root.mkdir()
    (root / "lib.py").write_text("value=1")
    git_run(root, ["init"])
    git_run(root, ["add","."])
    git_run(root, ["-c","user.name=test","-c","user.email=test@example.com","commit","-m","init"])
    class Runner:
        image = "fixture"
        def run(self, path, argv, **kw):
            assert kw["read_only_workspace"]
            assert (path / "test_issue2pr_frozen.py").read_bytes() == b"def test_a(): assert value == 2"
            marker = argv[-2]
            return SandboxResult(1, marker + json.dumps(dict(cases=1,collected=1,failed=1,passed=0, failure=dict(phase="call", error="AssertionError",line=1,origin=True))),
                                 image_id=self.image)
    quality = Quality(tmp_path, {}, Environment("3.11", [], (".",), []), Runner(), "HEAD")
    quality.freeze(root, b"def test_a(): assert value == 2")
    assert not (root / "test_issue2pr_frozen.py").exists()
    assert not candidate(root, "HEAD").diff
    assert quality.summary["repro_sha256"]



def test_resume_unknown_usage_blocks_batch(tmp_path, monkeypatch):
    issues = [dict(number=i, title="issue", body="body", state="open", repository="a/b",
                   html_url=f"https://github.com/a/b/issues/{i}") for i in (1, 2)]
    source = tmp_path / "input.json"
    source.write_text(json.dumps(issues))
    calls = []
    def run(job, folder):
        folder.mkdir()
        calls.append(job.issue["number"])
        (folder / "result.json").write_text(json.dumps({"status":"error","usage":{"unknown":1}}))
    monkeypatch.setattr(cli, "run_one", run)
    assert cli.main(["batch","a/b","--from-json",str(source),"--output",str(tmp_path),"--auto"]) == 1
    batch, = tmp_path.glob("batch-*")
    assert cli.main(["resume",str(batch),"--allow-model"]) == 1
    assert calls == [1]
    assert "pending" in (batch / "index.html").read_text(encoding="utf8")


def test_home_for_unprivileged_runner():
    from core.quick_environment import QuickSandbox
    argv = QuickSandbox().container_argv(Path.cwd(), ["python"], read_only_workspace=True)
    assert "HOME=/tmp" in argv and "none" in argv
