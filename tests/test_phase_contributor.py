"""No real GitHub writes, credentials or model calls."""
from types import SimpleNamespace as NS
import json
import subprocess

import pytest

from core.contribution import shortlist
from core.github import GitHubAPI, GitHubError, GitHubDraftPRPublisher
from core.quick_cli import main
from core.candidate import git_run
from core.workflow import IssueToPRWorkflow
from core.audit import TaskStore


def candidates(n=10):
    return [dict(number=i, body="steps to reproduce", title=str(i), labels=[], assigned=False)
            for i in range(1,n+1)]


def test_pr_rank_and_no_false_positive():
    calls = []
    def request(method,path):
        assert method == "GET"
        calls.append(path)
        number = len(calls)
        if number == 1:
            return {"items":[dict(body="fixes #1",state="open",number=800)]}
        if number == 2:
            return {"items":[dict(body="see #22 or other/repo#2",state="open",number=810)]}
        if number == 3:
            return {"items":[], "incomplete_results":True}
        if number == 4:
            raise GitHubError("403")
        pytest.fail("retried after denial")
    api = NS(list_open_issues=lambda repo:candidates(5),_request=request)
    rows = shortlist(api,"test/fixture")
    assert [r["number"] for r in rows] == [2,3,4,5,1]
    assert rows[-1]["related_prs"] == [{"number":800,"state":"open"}]
    calls.clear()
    assert [r["number"] for r in shortlist(api,"test/fixture",strict=True)] == [2]


def test_capped_and_strict_batch(monkeypatch):
    calls = []
    def request(method,path):
        calls.append(path)
        return dict(items=[], total_count=100)
    api = NS(list_open_issues=lambda repo:candidates(),_request=request)
    monkeypatch.setattr(GitHubAPI,"from_env",lambda:api)
    assert main(["batch","test/fixture","--auto"]) == 1
    assert len(calls) == 8


def test_doctor_redaction(monkeypatch,tmp_path,capsys):
    monkeypatch.setattr("core.quick_doctor._load_env", lambda: None)
    monkeypatch.setattr("core.quick_doctor._probe", lambda *args:"linux")
    monkeypatch.setattr("core.quick_doctor.shutil.disk_usage",lambda path:NS(free=3*2**30))
    monkeypatch.setenv("GITHUB_TOKEN","private-value")
    monkeypatch.setenv("DEEPSEEK_API_KEY","private-value")
    assert main(["doctor","--json","--output",str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "private-value" not in out and json.loads(out)["fix_ready"]
    monkeypatch.delenv("DEEPSEEK_API_KEY")
    assert main(["doctor","--json"]) == 1


def test_fork_publication_and_identity(tmp_path,monkeypatch):
    repo = tmp_path/"repo"
    repo.mkdir()
    git_run(repo, ["init","-q"])
    git_run(repo, ["config","user.name","Test"])
    git_run(repo, ["config","user.email","test@example.invalid"])
    (repo/"code.py").write_bytes(b"x=1\n")
    git_run(repo, ["add","."])
    git_run(repo, ["commit","-qm","base"])
    git_run(repo, ["remote","add","origin","https://github.com/test/up.git"])
    flow = IssueToPRWorkflow(TaskStore(tmp_path/"audit.db"),tmp_path/"work")
    ctx = flow.create_task(repo,"change x")
    tid = ctx.task_id
    digest = flow.submit_plan(tid,dict(goal="fix",affected_files=["code.py"],steps=["edit"],
                                         risks=[],allowed_commands=[["git","status"]]))
    flow.approve_plan(tid,digest,"test","approved")
    (ctx.workspace/"code.py").write_bytes(b"x=2\n")
    rev = flow.record_execution(tid,"1 passed",dict(passed=True,tests_exit_code=0))
    flow.approve_diff(tid,rev["review_sha256"],"test","approved")
    req = flow.prepare_draft_pr(tid,repository="test/up",fork_repository="alice/personal",
                                base_branch="main",head_branch="fix-x",title="Fix x")
    assert req["request"]["fork_repository"] == "alice/personal"
    flow.approve_publish(tid,req["request_sha256"],"test","approved")
    calls = []
    def git(root, argv, **kwargs):
        if argv[0] == "push":
            calls.append(argv)
            return subprocess.CompletedProcess(argv,0,stdout="")
        return git_run(root,argv,**kwargs)
    monkeypatch.setattr("core.github._git",git)
    api = GitHubAPI("fake")
    fork = dict(owner=dict(id=2),full_name="alice/personal",parent=dict(full_name="test/up"),
                fork=True,private=False,archived=False)
    def request(method,path,payload=None):
        if path == "/user":
            return {"id":1}
        if path == "/repos/alice/personal":
            return fork
        if method == "GET":
            assert "head=alice%3Afix-x" in path
            return []
        assert method == "POST" and path=="/repos/test/up/pulls"
        assert payload["draft"] and payload["head"]=="alice:fix-x"
        return dict(number=1,html_url="https://github.com/test/up/pull/1",draft=True,
                    head=dict(ref="fix-x",repo=dict(full_name="alice/personal"),
                              sha=git_run(ctx.workspace,["rev-parse","HEAD"]).stdout.strip()),
                    base=dict(ref="main",repo=dict(full_name="test/up")))
    monkeypatch.setattr(api,"_request",request)
    publisher = GitHubDraftPRPublisher(api)
    with pytest.raises(GitHubError,match="Fork"):
        flow.publish_draft_pr(tid,req["request_sha256"],publisher)
    assert not calls
    fork["owner"]["id"]=1
    rule = "url.https://example.invalid/.pushInsteadOf"
    git_run(ctx.workspace, ["config",rule,"https://github.com/alice/"])
    with pytest.raises(GitHubError, match="重写"):
        flow.publish_draft_pr(tid,req["request_sha256"],publisher)
    assert not calls
    git_run(ctx.workspace, ["config","--unset",rule])
    res = flow.publish_draft_pr(tid,req["request_sha256"],publisher)
    assert calls == [["push","https://github.com/alice/personal.git",res["commit"]+":refs/heads/fix-x"]]
    assert res["repository"]=="test/up" and res["draft"] is True
    assert git_run(ctx.workspace,["remote","get-url","origin"]).stdout.strip()=="https://github.com/test/up.git"



def test_recover_finished_job_once(tmp_path):
    from hashlib import sha256
    from core.interactive import Assistant
    bot = Assistant(tmp_path,None)
    key = "abcdef012345"
    bot.select("org/project",5)
    bot.s["job"] = key
    bot.begin("repair "+key)
    folder = tmp_path/key
    folder.mkdir()
    for path in ("candidate.patch","tests.log"):
        (folder/path).write_bytes(b"data")
    digest = sha256(b"data").hexdigest()
    data = dict(issue="https://github.com/org/project/issues/5",status="awaiting_diff_approval",
                diff_sha256=digest,test_report_sha256=digest,
                usage=dict(tokens=42,estimated_rmb=.3,calls=1,unknown=0))
    (folder/"result.json").write_text(json.dumps(data))
    line = dict(call=1,tokens=41,estimated_rmb=.3)
    (folder/"calls.jsonl").write_text(json.dumps(line))
    restored = Assistant(tmp_path,None)
    restored.turn("/resume "+bot.id)
    with pytest.raises(ValueError,match="账本"):
        restored.turn("/recover")
    assert restored.s["pending"]
    line["tokens"]=42
    (folder/"calls.jsonl").write_text(json.dumps(line))
    restored.turn("/recover")
    restored.turn("/recover")
    assert restored.available() == pytest.approx(1.7)
    assert restored.s["repair"]["calls"] == 1


def test_route_separation_and_integrity():
    from benchmark.reviewer_route_replay import decisions, route, summarize
    from benchmark.protocol import sha256_bytes
    diff = "diff --git a/f.py b/f.py\n"
    assert route(diff*2,0) == "baseline"
    assert route(diff*3,0) == route(diff,1) == route(diff+"x"*8001,0) == "evidence"
    item = dict(candidate_id="one",candidate_diff=diff,candidate_sha256=sha256_bytes(diff.encode()),
                public_test_report="ok",public_report_sha256=sha256_bytes(b"ok"),public_test_exit_code=0)
    assert decisions([item]) == decisions([dict(item,independent_resolved=False)])
    with pytest.raises(ValueError):
        decisions([dict(item,candidate_diff="edited")])
    row = dict(independent_outcome="tests_failed",known_tokens=3,valid_verdict=False,usage_complete=True)
    stats = summarize([row,dict(row,independent_outcome="blocked")])
    assert stats["outcomes"] == {"invalid":1,"unscored":1}
