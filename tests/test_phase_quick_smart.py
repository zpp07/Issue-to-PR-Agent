import json
import os
import sys
from types import SimpleNamespace as NS

import pytest

from core import quick_cli as cli, quick_auth, quick_insights, quick_triage
from core.candidate import git_run
from core.github import GitHubAPI, GitHubError
from core.interactive import Assistant
from core.quick_environment import discover
from core.quick_quality import Quality, Meter
from core.quick_recovery import diagnose
from tests.test_phase_interactive import API
from tests.test_phase_quick_cli import checkout, URL, FixtureRunner, response


def synthetic(tmp_path):
    root = checkout("sample/package",tmp_path)
    (root / "buggy.py").write_text("def decode_port(): return 2\n")
    (root / "tests/test_existing.py").write_text("from buggy import decode_port\n")
    (root / "tests/test_other.py").write_text("def test_x(): pass\n")
    git_run(root, ["add","."])
    return root


def test_static_targets_and_warnings(tmp_path):
    root = synthetic(tmp_path)
    data = quick_triage.analyze(root,discover(root),dict(title="decode_port fails", body="expected 1"))
    assert data["sources"][0]["symbols"] == {"decode_port":1}
    assert data["tests"] == {"tests/test_existing.py":"导入 buggy"}
    assert data["covered_sources"] == ["buggy.py"]
    assert not quick_triage.analyze(root,discover(root),dict(title="unknown"))["tests"]
    assert "非 Python" in quick_triage.assess(dict(title="TypeScript client"))[0]


def test_import_go_binding(tmp_path, monkeypatch):
    path = tmp_path / "issue.json"
    item = API().get_issue("sample/package",17)
    path.write_text(json.dumps(item))
    bot = Assistant(tmp_path, None, API())
    assert "导入" in bot.turn("/import "+str(path))
    calls = []
    monkeypatch.setattr(bot,"check",lambda *a,**kw:calls.append((a,kw)) or "ok")
    assert bot.turn("/go") == "ok"
    assert calls[0][1]["smart"]
    args = cli.build_parser().parse_args(["fix",URL,"--check"])
    bot.bind_input(args)
    assert args.issue_json == path
    path.write_text(json.dumps(dict(item,title="edited")))
    with pytest.raises(ValueError,match="已变化"):
        cli.fix(args,tmp_path,tmp_path,{})
    bot.turn("/issue 31")
    assert "imported" not in bot.s
    assert bot.turn("帮我修复 "+URL+"，预算不超过0.5元") == "ok"
    assert bot.s["budget"] == .5 and not bot.s["chat"]
    path.write_text(json.dumps(dict(item,title="TypeScript client")))
    bot.turn("/import "+str(path))
    assert "非 Python" in bot.turn("/go")
    assert len(calls)==2
    bot.db.close()


def test_reader_is_not_publish_authority(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN",raising=False)
    monkeypatch.delenv("ISSUE2PR_SESSION_READER",raising=False)
    monkeypatch.setattr(quick_auth,"preference",lambda:tmp_path/"reader")
    monkeypatch.setattr(sys.stdin,"isatty",lambda:True)
    monkeypatch.setattr(quick_auth.getpass,"getpass",lambda *_:"fake-do-not-print")
    monkeypatch.setattr(GitHubAPI,"_request",lambda *a:dict(resources={
        key:dict(limit=100,remaining=98,reset=2000000000) for key in ("core","search")}))
    msg = quick_auth.login("session",interactive=True)
    assert "98/100" in msg and "fake-do-not-print" not in msg
    assert quick_auth.reader()._token == "fake-do-not-print"
    with pytest.raises(GitHubError):
        GitHubAPI.from_env().require_write_auth()
    quick_auth.login("logout")
    assert quick_auth.source()=="anonymous"
    monkeypatch.setattr(quick_auth,"gh_token",lambda:"fake")
    quick_auth.login("gh")
    assert quick_auth.preference().read_text()=="gh"
    assert quick_auth.reader()._token == "fake"
    quick_auth.login("logout")


def test_storage_expired_only(tmp_path):
    root=tmp_path/".issue-cache"
    root.mkdir()
    old=root/("a"*64+".json")
    current=root/("b"*64+".json")
    other=root/"mine.json"
    for f in old,current,other:
        f.write_text("{}")
    for f in old,other:
        os.utime(f,(1,1))
    quick_insights.cache(tmp_path, True, lambda *_:False)
    assert old.exists()
    quick_insights.cache(tmp_path, True, lambda *_:True)
    assert not old.exists() and current.exists() and other.exists()


def test_usage_by_role_and_review(tmp_path):
    args=cli.build_parser().parse_args(["fix",URL,"--review-model","other"])
    seen=[]
    def call(**kwargs):
        seen.append(kwargs["model"])
        return response("finish")
    summary=dict(stage="planning",mode="quality")
    meter=Meter(NS(chat=NS(completions=NS(create=call))),args,tmp_path,summary)
    meter.create(model="first",messages=[])
    q=Quality(tmp_path,summary,None,None,None)
    q.role("Reviewer",1)
    q.repro=b"test"
    summary["rounds"]=[{}]
    assert not q.brief_review(NS(diff="x",paths=["buggy.py"]))
    summary["mode"]="balanced"
    assert q.brief_review(NS(diff="x",paths=["buggy.py"]))
    assert not q.brief_review(NS(diff="+async def foo()",paths=["buggy.py"]))
    meter.create(model="first",messages=[],tools=[{"function":{"name":"review_finish"}}])
    assert seen==["first","other"]
    assert set(summary["role_usage"])=={"Planner","Reviewer"}
    assert sum(r["tokens"] for r in summary["role_usage"].values())==meter.stats["tokens"]


def test_automatic_scope_gap(tmp_path):
    summary=dict(automatic_focus=True,triage={"covered_sources":["first.py"]},baseline_collected=1)
    q=Quality(tmp_path,summary,None,None,None)
    patch=NS(diff="new",paths=["another.py"],tree="x")
    code,_=q.checkpoint(None,patch,0,"",{"junit":dict(collected=1,passed=1)})
    assert code and "another.py" in diagnose(summary)


def test_checked_smart_drift_before_model(tmp_path,monkeypatch):
    monkeypatch.setattr(cli, "clone_public_repository", checkout)
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare",lambda *_:FixtureRunner())
    monkeypatch.setattr(cli,"make_client",lambda **_:pytest.fail("unexpected model request"))
    issue = dict(API().get_issue("sample/package",17),title="buggy.py")
    snap = tmp_path/"issue.json"
    snap.write_text(json.dumps(issue))
    args=["fix",URL,"--smart","--issue-json",str(snap),"--output",str(tmp_path),
          "--min-free-mib","1","--python",f"3.{sys.version_info.minor}"]
    assert cli.main([*args,"--check"])==0
    folder,=tmp_path.glob("*/result.json")
    old=json.loads(folder.read_bytes())
    assert old["smart"]
    snap.write_text(json.dumps(dict(issue,body="drift")))
    assert cli.main([*args,"--checked",folder.parent.name])==1
    changed,=[p for p in tmp_path.glob("*/result.json") if p != folder]
    assert "变化" in json.loads(changed.read_bytes())["reason"]

def test_smart_roundtrip_fixed_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2025-01-01T00:00:00Z")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2025-01-01T00:00:00Z")

    def clone(repo, parent, **kwargs):
        root = checkout(repo, parent)
        (root/"tests/test_existing.py").write_text("import buggy\ndef test_existing(): assert buggy.x > 0\n")
        git_run(root, ["add", "."])
        git_run(root, ["-c","user.name=test","-c","user.email=t@example.org","commit","-m","import"])
        return root

    monkeypatch.setattr(cli, "clone_public_repository", clone)
    monkeypatch.setattr(cli.quick_admission, "require_runtime", lambda paid: None)
    monkeypatch.setattr(cli, "prepare", lambda *_: FixtureRunner())
    item = dict(API().get_issue("sample/package",17),title="buggy.py wrong x")
    snap = tmp_path/"issue.json"
    snap.write_text(json.dumps(item))
    replies = iter([
        response("plan_finish", goal="fix", affected_files=["buggy.py","test_new.py"],
                 steps=["fix"], risks=["test"], allowed_commands=[]),
        response("replace_text", path="buggy.py", old="x = 1", new="x = 2"),
        response("write_file", path="test_new.py",content="def test_new():\n    import buggy\n    assert buggy.x == 2\n"),
        response("finish",result="done"),
        response("review_finish",passed=True,issues=[]),
    ])
    monkeypatch.setattr(cli,"make_client",lambda **_:NS(chat=NS(completions=NS(create=lambda **kw:next(replies)))))
    options=["fix",URL,"--smart","--issue-json",str(snap),"--output",str(tmp_path),
             "--min-free-mib","1","--python",f"3.{sys.version_info.minor}"]
    assert cli.main([*options,"--check"])==0
    path,=tmp_path.glob("*/result.json")
    pre=json.loads(path.read_bytes())
    assert pre["automatic_focus"] and pre["baseline_collected"]==1
    assert cli.main([*options,"--checked",path.parent.name,"--auto","--adaptive"])==0
    patch,=tmp_path.glob("*/candidate.patch")
    result=json.loads((patch.parent/"result.json").read_bytes())
    assert result["status"]=="awaiting_diff_approval"
    assert result["rounds"][0]["passed"]==2
    assert set(result["role_usage"])=={"Planner","Coder","Reviewer"}
    assert result["checked"]==path.parent.name


def test_high_fanout_prefers_direct_calls_and_symbol_files(tmp_path):
    root = synthetic(tmp_path)
    (root/"buggy.py").write_text("class PortParser:\n    def decode_port(self): pass\n")
    for i in range(7):
        (root/f"tests/test_noise{i}.py").write_text("from buggy import Other\n")
    (root/"tests/test_port_parser.py").write_text("from buggy import PortParser\n")
    (root/"tests/test_other.py").write_text("import buggy\ndef test_port(): parser.decode_port()\n")
    git_run(root, ["add", "."])
    data = quick_triage.analyze(root, discover(root), dict(title="PortParser.decode_port fails"))
    assert set(data["tests"]) == {"tests/test_port_parser.py", "tests/test_other.py"}
    assert len(quick_triage.analyze(root, discover(root), dict(title="buggy module"))["tests"]) >= 7


def test_failed_go_does_not_reuse_prior_check_or_fall_back_to_full(tmp_path, monkeypatch):
    from core import quick_jobs
    bot = Assistant(tmp_path, lambda *_: pytest.fail("unexpected paid confirmation"), API(), background=True)
    bot.turn("/repo sample/package")
    bot.s["last_check"] = {"issue": URL, "smart": True}
    monkeypatch.setattr(quick_jobs, "launch", lambda *args: "started")
    assert bot.turn("/go 17") == "started"
    quick_jobs.remember_check(bot.s, {"status":"preflight_failed"})
    assert "last_check" not in bot.s
    with pytest.raises(ValueError, match="智能预检未成功"):
        bot.turn("/fix")
    quick_jobs.remember_check(bot.s, dict(status="collection_passed", issue=URL, test_scope="default",
                                         baseline_collected=12, elapsed_seconds=1))
    assert "smart_pending" not in bot.s
    bot.db.close()
