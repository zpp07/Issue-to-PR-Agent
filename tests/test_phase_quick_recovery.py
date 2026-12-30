import base64
import hashlib
import json
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli
from core.candidate import git_run
from core.contribution import _guide
from core.interactive import Assistant
from core.quick_jobs import remember_check
from core.quick_quality import Quality, InvalidReproduction
from core.quick_recovery import last_patch
from core.sandbox import SandboxResult
from tests.test_phase_interactive import Fake, API, call
from tests.test_phase_quick_cli import checkout, response, URL, FixtureRunner


def test_guide_wrapped_or_invalid():
    encoded = base64.b64encode(("指南" * 1800).encode()).decode()
    doc = dict(encoding="base64", content="\n".join(encoded[i:i+60] for i in range(0,len(encoded),60)))
    api = NS(_request=lambda *_: doc)
    assert _guide(api, "a/b").endswith("指南" * 700)
    doc["content"] = "broken!"
    assert "无效" in _guide(api, "a/b")


def test_scope_and_paste(tmp_path):
    previews = []
    b = Assistant(tmp_path, lambda text, _: previews.append(text), API(), Fake(call("propose","fix","31")))
    assert "#31" in b.turn("/repo a/b\r\n/issue 31")
    assert "steps" in b.turn("/issue full")
    with pytest.raises(ValueError):
        b.turn("/repo x/y\n/fix 31")
    assert b.s["repo"] == "a/b"
    remember_check(b.s, dict(issue="https://github.com/a/b/issues/31", test_scope="focused",
                             status="baseline_passed", baseline_collected=24, elapsed_seconds=80))
    b.turn("直接修复")
    assert "定向" in previews[-1] and "24 项" in previews[-1]
    b.turn("/fix full")
    assert "默认范围" in previews[-1]
    b.turn("/fix 32")
    assert "默认范围" in previews[-1]
    assert json.loads(b.turn("/status --json"))["repo"] == "a/b"
    b.db.close()


@pytest.mark.parametrize("line,valid", [
    ("assert buggy.x == 2", True),
    ("raise RuntimeError('503')", False),
    ("assert False", False),
    ("assert buggy.x == 1", False),
    ("with pytest.raises(ValueError): int('3')", True),
])
def test_actual_failure_site(tmp_path, line, valid):
    root = checkout("sample/package", tmp_path)
    base = git_run(root, ["rev-parse", "HEAD"]).stdout.strip()
    q = Quality(tmp_path, {}, NS(pythonpath=(".",)), FixtureRunner(), base)
    source = ("def test_x():\n    import buggy,pytest\n    " + line + "\n").encode()
    if valid:
        q.freeze(root, source)
        assert q.summary["repro_sha256"]
    else:
        with pytest.raises((InvalidReproduction,RuntimeError)):
            q.freeze(root, source)
        assert not q.summary.get("repro_sha256")


@pytest.mark.parametrize("mode", ["timeout","unchanged","tool","budget","budget_fail","invalid"])
def test_product_stop_and_tool(tmp_path, monkeypatch, mode):
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.GitHubAPI, "get_issue", lambda self, repo, n: dict(
        repository=repo, number=n, title="fix", body="x should be 2", html_url=URL, state="open"))
    runs = []

    class Runner(FixtureRunner):
        def run(self, workspace, argv, **kwargs):
            if "--collect-only" not in argv:
                runs.append(argv)
                if mode == "timeout":
                    return SandboxResult(124, "timeout", True, self.image)
            return super().run(workspace, argv, **kwargs)
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: Runner())
    replies = [
        response("plan_finish", goal="fix", affected_files=["buggy.py","test_new.py"],
                 steps=["repair"], risks=["minimal"], allowed_commands=[["python","-m","pytest","-q"]]),
        response("replace_text", path="buggy.py", old="x = 1", new="x = 2"),
        response("write_file", path="test_new.py", content="def test_new():\n    import buggy\n    assert buggy.x == "
                 + ("3" if mode in ("unchanged","budget_fail") else "2") + "\n"),
    ]
    if mode == "tool":
        replies.extend([response("run_tests", argv=["invalid"]), response("run_tests"), response("run_tests")])
    replies.append(response("finish", result="done"))
    if mode == "unchanged":
        replies.append(response("finish", result="same"))
    if mode == "tool":
        replies.append(response("review_finish", passed=True, issues=[]))
    if mode == "invalid":
        def bad():
            return NS(usage=NS(prompt_tokens=5,completion_tokens=3),choices=[NS(message=NS(
                content="def test_repro():\n    raise RuntimeError('503')"))])
        replies = [bad(), bad()]
    requests = []
    def request(**kwargs):
        requests.append(kwargs)
        return replies.pop(0)
    monkeypatch.setattr(cli,"make_client",lambda **_: NS(chat=NS(completions=NS(create=request))))
    extra = (["--max-calls","3"] if mode.startswith("budget") else
             ["--reproduce"] if mode == "invalid" else [])
    exit_code = cli.main(["fix",URL,"--output",str(tmp_path),"--auto","--adaptive",
                          "--min-free-mib","1","--python",f"3.{sys.version_info.minor}", *extra])
    path, = tmp_path.glob("*/result.json")
    row = json.loads(path.read_bytes())
    if mode == "invalid":
        assert row["status"] == "invalid_reproduction" and len(requests)==2
        assert not row["rounds"] and (path.parent/"invalid-repro/repro.log").is_file()
        return
    assert exit_code == (0 if mode=="tool" else 1)
    assert len(row["rounds"]) == 1
    assert len(runs) == (2 if mode == "tool" else 1)
    if mode == "tool":
        assert row["status"] == "awaiting_diff_approval"
        assert "test_new.py" in runs[0]
        assert "run_tests" in {tool["function"]["name"] for tool in requests[1]["tools"]}
        assert "run_tests" not in {tool["function"]["name"] for tool in requests[-1]["tools"]}
    else:
        assert row["stop_reason"] and row["status"] == "validation_failed"
        assert last_patch(path.parent, row)
        if mode.startswith("budget"):
            assert len(requests) == 3 and not row["reviewer_started"]
            assert row["review_skipped"] == "model_limit"
            assert row["final_check_tree"] == row["rounds"][0]["tree"]
            assert row["validation_state"] == ("passed" if mode == "budget" else "failed")
            assert "当前补丁未审查" in (path.parent/"review.html").read_text(encoding="utf8")
            assert not (path.parent/"unverified.diff").exists()
        assert not (path.parent / "candidate.patch").exists()
        with pytest.raises(ValueError):
            last_patch(path.parent, dict(row, diff_sha256=hashlib.sha256(b"other").hexdigest()))


def test_retry_exact_candidate_no_approval(tmp_path, monkeypatch):
    from core.quick_cache import store_pack
    from core.candidate import candidate
    from core import quick_recovery
    from core.sandbox import DockerLimits
    source = tmp_path / "0123456789ab"
    (source / "round-1").mkdir(parents=True)
    root = checkout("sample/package", tmp_path)
    head = git_run(root, ["rev-parse","HEAD"]).stdout.strip()
    key = hashlib.sha256(b"sample/package").hexdigest()
    store_pack(root, tmp_path / ".repo-cache", key, head)
    (root/"buggy.py").write_text("x = 2\n")
    patch = candidate(root, head)
    digest = hashlib.sha256(patch.diff.encode()).hexdigest()
    (source/"round-1/unapproved.diff").write_bytes(patch.diff.encode())
    runner = FixtureRunner()
    runner.image = "sha256:" + "f"*64
    runner.limits = DockerLimits()
    old = dict(status="validation_failed", base_commit=head, image=runner.image,
               issue=URL, test_timeout=60, environment={"python":f"3.{sys.version_info.minor}"},
               rounds=[dict(tree=patch.tree, diff_sha256=digest, public_exit=124)], diff_sha256=digest)
    raw = json.dumps(old).encode()
    (source/"result.json").write_bytes(raw)
    monkeypatch.setattr(quick_recovery,"prepare",lambda *_:runner)
    monkeypatch.setattr(cli, "make_client", lambda **_: pytest.fail("no paid calls"))
    bot = Assistant(tmp_path, None, API(), Fake())
    bot.turn("/task " + source.name)
    assert "未批准" in bot.turn("/diff")
    assert "recheck_passed" in bot.turn("/retry full")
    folder = bot.folder()
    assert folder != source and not (folder/"candidate.patch").exists()
    assert "仅重验" in bot.turn("/diagnose")
    with pytest.raises(ValueError, match="请使用原任务 ID"):
        quick_recovery.retry(NS(check=True, retry_from=folder.name, url=URL), tmp_path/"another", tmp_path, {})
    assert (source/"result.json").read_bytes() == raw
    assert "未批准" in bot.turn("/diff")
    bot.db.close()
