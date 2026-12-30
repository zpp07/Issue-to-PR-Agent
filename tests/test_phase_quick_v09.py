import json
import os
from types import SimpleNamespace as NS

import pytest

from core import quick_admission, quick_cli as cli, quick_node
from core.candidate import git_run
from core.interactive import Assistant
from tests.test_phase_interactive import API
from tests.test_phase_quick_cli import URL, response, checkout


def issue(**extra):
    return {**API().get_issue("sample/package",17), **extra}


def test_closed_no_bypass_and_no_wait_loop(tmp_path,monkeypatch):
    snap = tmp_path / "i.json"
    item = issue(title="TypeScript client: support embedding", state="closed",
                 body="### Acceptance Criteria\n- [ ] support cancellation\n- [ ] covered by tests")
    snap.write_text(json.dumps(item))
    b = Assistant(tmp_path, lambda *_:pytest.fail("asked for repair"), API())
    b.turn("/import "+str(snap))
    for command in ["/go", "/jobs\n/wait\n/explore\n/status", "/fix", "/fix full", "/check", "/criteria"]:
        assert "issue_closed" in b.turn(command)
    assert "support cancellation" in b.turn("/criteria")
    assert "缺少明确复现" not in b.turn("/criteria")
    assert "/help" in b.turn("/he")
    assert "pull/10" not in b.turn("/related")
    with pytest.raises(ValueError):
        b.turn("/jobs\n/fix")
    assert not b.s.get("background")
    b.db.close()
    monkeypatch.setattr(quick_admission,"require_runtime",lambda *_:pytest.fail("runtime check"))
    monkeypatch.setattr(cli,"clone_public_repository",lambda *_:pytest.fail("clone"))
    for flags in (["--auto"],["--check"],["--inspect-only"]):
        assert cli.main(["fix",URL,"--issue-json",str(snap),"--output",str(tmp_path),*flags])==1
    batch=tmp_path/"batch.json"
    batch.write_text(json.dumps([item]))
    assert cli.main(["batch","sample/package","--from-json",str(batch),"--output",str(tmp_path),"--auto"])==1
    rows=[json.loads(path.read_bytes()) for path in tmp_path.rglob("result.json")]
    assert len(rows)==4 and all(r["status"]=="issue_closed" and "usage" not in r for r in rows)


def test_runtime_before_clone(tmp_path,monkeypatch):
    from core import quick_doctor
    snap=tmp_path/"i.json"
    snap.write_text(json.dumps(issue()))
    monkeypatch.setattr(quick_doctor, "_probe", lambda *_:"")
    monkeypatch.setattr(cli,"clone_public_repository",lambda *a,**kw:pytest.fail("clone before Docker"))
    assert cli.main(["fix",URL,"--issue-json",str(snap),"--check","--output",str(tmp_path)])==1
    row=json.loads(next(tmp_path.glob("*/result.json")).read_bytes())
    assert row["status"]=="environment_blocked" and "Docker" in row["reason"]
    assert not row.get("timings")


def test_estimates_insufficient_and_historical(tmp_path):
    prior=dict(issue=URL,test_scope="default",baseline_collected=30,elapsed_seconds=2)
    def estimate():
        return quick_admission.forecast(tmp_path,issue(),"balanced","abc",prior)
    assert "不估价" in estimate()
    for i in range(5):
        folder=tmp_path/f"{i:012x}"
        folder.mkdir()
        row=dict(prior,mode="balanced",model="abc",usage=dict(calls=3,tokens=i+1,estimated_rmb=.3))
        (folder/"result.json").write_text(json.dumps(row))
    assert "中间 50%" in estimate()


def node_project(repo,parent,extension="ts",**kwargs):
    root=checkout(repo,parent)
    (root/"package.json").write_text("{}")
    pkg=root/"clients"/"widget"
    pkg.mkdir(parents=True)
    (pkg/"package.json").write_text('{"type":"module","scripts":{"test":"node --test"}}')
    arg="x: number" if extension=="ts" else "x"
    (pkg/("math."+extension)).write_text("export function double("+arg+") { return x + 2 }\n")
    (pkg/"math.test.mjs").write_text("import test from 'node:test'; import assert from 'node:assert/strict'; "
        "import {double} from './math."+extension+"'; test('existing',()=>assert.equal(double(2),4))")
    git_run(root,["add","."])
    git_run(root,["-c","user.name=test","-c","user.email=t@example.com","commit","-m","node"])
    return root


def test_node_adapter(tmp_path):
    root=node_project("sample/package",tmp_path)
    with pytest.raises(ValueError):
        quick_node.discover_node(root,issue())
    env=quick_node.discover_node(root,issue(body="clients/widget/"))
    assert env.package=="clients/widget" and len(env.tests)==1
    for name in ["clients/widget/math.test.mjs","clients/widget/package.json","../x.js","buggy.py"]:
        with pytest.raises(ValueError):
            quick_node.select_node(dict(allowed_commands=[],affected_files=[name]),root,env)
    for runner in ["vitest","jest"]:
        (root/"clients/widget/package.json").write_text(json.dumps({"scripts":{"test":runner}}))
        env=quick_node.discover_node(root,issue(body="clients/widget/"))
        assert env.runner==runner
        assert quick_node.command(env,env.tests,"marker")[-1]=="math.test.mjs"


@pytest.mark.skipif(not os.getenv("ISSUE2PR_TEST_NODE_IMAGE"),reason="requires explicit trusted Docker Node image")
@pytest.mark.parametrize("lang,ext",[("TypeScript","ts"),("JavaScript","js")])
def test_node_product_docker(tmp_path,monkeypatch,lang,ext):
    image=os.environ["ISSUE2PR_TEST_NODE_IMAGE"]
    monkeypatch.setenv("DEEPSEEK_API_KEY","offline-stub")
    monkeypatch.setattr(cli,"clone_public_repository",lambda repo,parent,**kw:node_project(repo,parent,ext))
    snap=tmp_path/"i.json"
    snap.write_text(json.dumps(issue(title=lang+" bug in double",body="clients/widget/ double(4) should be 8")))
    path="clients/widget/math."+ext
    replies=iter([response("plan_finish",goal="fix",affected_files=[path],steps=["fix"],risks=[],allowed_commands=[]),
                  response("replace_text",path=path,old="x + 2",new="x * 2"),response("finish",result="done"),
                  response("review_finish",passed=True,issues=[])])
    monkeypatch.setattr(cli,"make_client",lambda **_:NS(chat=NS(completions=NS(create=lambda **kw:next(replies)))))
    repro=tmp_path/"fixture.mjs"
    repro.write_text("import test from 'node:test'; import assert from 'node:assert/strict'; "
                     "import {double} from './math."+ext+"'; test('regression',()=>assert.equal(double(4),8))")
    args=["fix",URL,"--smart","--issue-json",str(snap),"--output",str(tmp_path),
          "--node-image",image,"--auto","--repro",str(repro)]
    assert cli.main(args)==0
    out=next(tmp_path.glob("*/result.json")).parent
    result=json.loads((out/"result.json").read_bytes())
    assert result["status"]=="awaiting_diff_approval" and result["level"]=="L3"
    assert result["image"]==image and result["rounds"][0]["repro_exit"]==0
    assert json.loads((out/"repro.json").read_bytes())["exit_code"]==1
    assert path in (out/"candidate.patch").read_text()


@pytest.mark.skipif(not os.getenv("ISSUE2PR_TEST_FRAMEWORK_IMAGE"),reason="requires a trusted Jest + Vitest image")
@pytest.mark.parametrize("runner",["jest","vitest"])
def test_framework_docker(tmp_path,runner):
    from core.verification import verify_public
    from core.candidate import candidate
    root=node_project("sample/package",tmp_path,"js")
    package=root/"clients/widget"
    (package/"package.json").write_text(json.dumps({"scripts":{"test":runner}}))
    (package/"math.test.mjs").unlink()
    suite=package/"math.test.js"
    stmt="import {test,expect} from 'vitest';" if runner=="vitest" else ""
    suite.write_text(stmt+"test('example',()=>expect(2).toBe(2))")
    git_run(root,["add","."])
    git_run(root,["-c","user.name=test","-c","user.email=t@example.com","commit","-m","suite"])
    base=git_run(root,["rev-parse","HEAD"]).stdout.strip()
    env=quick_node.discover_node(root,issue(body="clients/widget/"))
    sandbox=quick_node.prepare_node(os.environ["ISSUE2PR_TEST_FRAMEWORK_IMAGE"])
    def run():
        return verify_public(root,env.tests,sandbox,base_commit=base,expected_tree=candidate(root,base).tree,node=env)
    code,log,e=run()
    assert code==0 and e["junit"]["passed"]==1,log
    suite.write_text(stmt+"test('example',()=>expect(2).toBe(3))")
    code,log,e=run()
    assert code and e["observed_counts"]["failed"]==1,log


def test_auto_policy_and_offline_commands(tmp_path):
    previews = []
    bot = Assistant(tmp_path, lambda msg, _: previews.append(msg), API())
    bot.turn("/repo sample/package")
    bot.turn("/issue 17")
    bot.turn("/mode auto")
    bot.s["last_check"]=dict(issue=URL,test_scope="focused",baseline_collected=17,elapsed_seconds=2)
    assert "economy" in bot.turn("预计费用")
    assert "取消" in bot.turn("/fix")
    assert "economy" in previews[-1] and not bot.s["chat"]
    assert "缺陷" in bot.turn("验收标准")
    assert "没有可确认" in bot.turn("/recommend")
    bot.db.close()


def test_offline_comparison_requires_matching_evidence():
    from benchmark.quick_pairs import compare
    task=dict(issue=URL,base_commit="a"*40,issue_sha256="b"*64,protocol_sha256="c"*64,evaluator_sha256="d"*64)
    manifest=dict(arms=["product","control"],tasks=[task])
    a=dict(task,arm="product",independent="blocked",evidence_sha256="a"*64)
    b=dict(task,arm="control",independent="passed",cost_rmb=1.0,seconds=5,evidence_sha256="b"*64)
    assert not compare(manifest,[a])["complete"]
    with pytest.raises(ValueError):
        compare(manifest,[a,dict(b,base_commit="b"*40)])
    summary=compare(manifest,[a,b])["summary"]
    assert summary["product"]["total_cost_rmb"] is None
    assert summary["product"]["outcomes"]["blocked"]==1
    assert summary["control"]["outcomes"]["passed"]==1
