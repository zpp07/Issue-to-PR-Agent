import json
from types import SimpleNamespace as NS

import pytest

from core.interactive import Assistant
from core.quick_report import report, publish
from core.quick_cli import run_one, build_parser
from core.workflow import IssueToPRWorkflow
from core.audit import TaskStore
from core.candidate import git_run


class API:
    def get_issue(self, repo, n):
        return dict(repository=repo, html_url=f"https://github.com/{repo}/issues/{n}",
                    number=n, state="open", title=f"bug {n}", body="steps pytest")

    def list_open_issues(self, repo):
        return [dict(self.get_issue(repo,n), assigned=False, labels=[]) for n in [31,44,72]]

    def _request(self, method, path):
        assert method == "GET"
        if "search" in path:
            return {"items":[dict(number=10,state="open",title="related",body="See #31 #44 #72")]}
        if "contents" in path:
            return dict(encoding="base64",content="YWJj")
        return dict(self.get_issue("a/b",44),assignees=[dict(login="Dev")])


def call(name,action,arg):
    return {"tool_calls":[dict(id="1",function=dict(name=name,arguments=json.dumps(
        dict(action=action,argument=arg))))],"role":"assistant","content":None}


class Fake:
    def __init__(self,*items):
        self.items = list(items)
        self.chat = NS(completions=self)

    def create(self,**kwargs):
        item = self.items.pop(0)
        if isinstance(item,Exception):
            raise item
        return NS(usage=NS(prompt_tokens=100,completion_tokens=20),choices=[NS(message=item)])


def test_select_resume_and_switch(tmp_path):
    bot = Assistant(tmp_path,None,API(),Fake(call("lookup","issues","3"),dict(content="三个候选")))
    assert "@2 → #44" in bot.turn("帮我分析a/b的三个候选，先不要修")
    assert bot.s["chat"]["calls"] == 2
    other = Assistant(tmp_path,None,API(),Fake())
    other.turn("/resume "+bot.id)
    assert "#44" in other.turn("第二个")
    assert "Dev" in other.turn("/analyze @2")
    assert "/pull/10" in other.turn("/analyze @2")
    assert "abc" in other.turn("/analyze @2")
    assert "#2 " in other.turn("/issue 2")
    assert other.s["chat"]["calls"] == 2
    other.turn("/repo z/y")
    with pytest.raises(ValueError):
        other.turn("第二个")
    with pytest.raises(RuntimeError):
        bot.turn("/budget 3")


@pytest.mark.parametrize("op",["publish","shell","budget","approve","resume"])
def test_unauthorized(tmp_path,op):
    bot = Assistant(tmp_path,None,API(),Fake(call("lookup",op,"main")))
    with pytest.raises(ValueError,match="拒绝"):
        bot.turn("查看 issue")
    assert bot.s["chat"]["calls"] == 1 and not bot.s["pending"]


def test_no_silent_fix(tmp_path):
    bot = Assistant(tmp_path,lambda *_:False,API(),Fake(call("propose","fix","@2")))
    bot.turn("/repo a/b")
    bot.turn("/issues")
    assert "取消" in bot.turn("修复第二个吧")
    assert not bot.s["job"] and not bot.s["repair"]


def test_unknown_blocks_future_calls(tmp_path):
    bot = Assistant(tmp_path,None,API(),Fake(RuntimeError()))
    with pytest.raises(RuntimeError):
        bot.turn("hi")
    assert bot.s["chat"]["unknown"] == 1
    with pytest.raises(ValueError):
        bot.turn("hi")
    assert "未知 1" in bot.turn("/cost")


def test_fix_and_batch(tmp_path,monkeypatch):
    bot = Assistant(tmp_path,lambda *_:True,API(),Fake(call("propose","fix","@2")))
    bot.turn("/repo a/b")
    bot.turn("/issues")
    def fake(args,folder):
        folder.mkdir()
        assert args.auto and args.adaptive and args.reproduce and args.budget < 2
        (folder/"result.json").write_text(json.dumps(dict(issue=args.url,status="error",
                usage=dict(calls=1,estimated_rmb=.2,tokens=100))))
        return 1
    monkeypatch.setattr("core.interactive.run_one",fake)
    bot.turn("请修好第二个")
    assert bot.s["number"] == 44
    assert "index.html" in bot.turn("/batch @1 @3")
    assert bot.s["batch"]+"/31" in bot.turn("/tasks")
    assert bot.s["repair"]["calls"] == 3
    assert bot.s["chat"]["calls"] == 1
    assert bot.available() == pytest.approx(1.39964)
    assert "issues/31" in bot.turn("/task "+bot.s["batch"]+"/31")
    assert "100 tokens" in bot.turn("/cost")


def test_interrupted(tmp_path,monkeypatch):
    def stop(args,folder,scratch,summary):
        assert scratch.is_dir()
        raise KeyboardInterrupt
    monkeypatch.setattr("core.quick_cli.fix",stop)
    args = build_parser().parse_args(["fix","https://github.com/a/b/issues/1","--keep-workspace"])
    folder = tmp_path/"run"
    assert run_one(args,folder) == 2
    assert "interrupted" in (folder/"review.html").read_text(encoding="utf8")


def test_publish_two_exact_gates(tmp_path):
    repo = tmp_path/"checkout"/"repo"
    repo.mkdir(parents=True)
    git_run(repo,["init"])
    (repo/"sample.py").write_bytes(b"value=1\n")
    git_run(repo,["add","sample.py"])
    git_run(repo,["-c","user.name=Test","-c","user.email=t@example.invalid","commit","-m","init"])
    flow = IssueToPRWorkflow(TaskStore(tmp_path/"audit.sqlite3"),tmp_path/"checkout"/"work")
    ctx = flow.create_task(repo,"fix")
    tid = ctx.task_id
    plan = dict(goal="fix",affected_files=["sample.py"],steps=["edit"],risks=[],
                allowed_commands=[["python","-m","pytest","-q"]])
    flow.approve_plan(tid,flow.submit_plan(tid,plan),"tester","approved")
    (ctx.workspace/"sample.py").write_bytes(b"value=2\n")
    hashes = flow.record_execution(tid,"passed",dict(passed=True,tests_exit_code=0))
    (tmp_path/"candidate.patch").write_bytes(flow.store.latest_artifact(tid,"diff")["content"].encode())
    (tmp_path/"tests.log").write_bytes(b"passed")
    data = dict(hashes,issue="https://github.com/a/b/issues/31",task_id=tid,base_commit=ctx.base_commit,
                retained=True,title="<script>x</script>",status="awaiting_diff_approval")
    (tmp_path/"result.json").write_text(json.dumps(data))
    assert "<script>" not in report(tmp_path).read_text(encoding="utf8")
    fake = NS(publish=lambda **k:dict(draft=True,repository="a/b",number=1))
    publish(tmp_path,"main",lambda *_:False,fake)
    assert flow.store.task(tid)["status"]=="awaiting_diff_approval"
    publish(tmp_path,"main",lambda _,p:p.startswith("approve "),fake)
    assert flow.store.task(tid)["status"]=="awaiting_publish_approval"
    (tmp_path/"tests.log").write_bytes(b"changed")
    with pytest.raises(ValueError):
        publish(tmp_path,"main",lambda *_:True,fake)
    (tmp_path/"tests.log").write_bytes(b"passed")
    publish(tmp_path,"main",lambda *_:True,fake)
    assert flow.store.task(tid)["status"]=="draft_pr_created"



def test_403_recovers_candidate_list_without_retry(tmp_path):
    from core.github import GitHubError

    class Limited(API):
        requests = 0

        def _request(self, method, path):
            self.requests += 1
            raise GitHubError("GitHub API GET 返回 HTTP 403")

    api = Limited()
    bot = Assistant(tmp_path,None,api,Fake(call("lookup","analyze","@1")))
    bot.turn("/repo a/b")
    bot.turn("/issues 3")
    text = bot.turn("对比三个候选")
    assert "403" in text and "#72" in text and bot.s["number"] is None
    assert bot.s["chat"]["calls"] == 1
    restored = Assistant(tmp_path,None,api,Fake())
    restored.turn("/resume "+bot.id)
    assert "#31" in restored.turn("/list") and api.requests == 2
    assert restored.turn("/analyze").count("关联 PR 未知") == 3
    assert api.requests == 3 and restored.s["chat"]["calls"] == 1


def test_analyze_list_no_selection(tmp_path):
    bot = Assistant(tmp_path,None,API(),Fake())
    bot.turn("/repo a/b")
    assert "/issues 3" in bot.turn("/analyze")
    bot.turn("/issues 3")
    text = bot.turn("/analyze")
    assert text.count("/pull/10") == 3 and text.count("CONTRIBUTING.md") == 1
    assert not bot.s["number"]
    bot.turn("/issue @2")
    assert bot.turn("/analyze").count("/pull/10") == 1
    assert bot.turn("/analyze all").count("/pull/10") == 3 and bot.s["number"] == 44


@pytest.mark.parametrize("headers,expected", [
    ({"X-RateLimit-Remaining":"0","X-RateLimit-Reset":"1797604857"},"重置时间"),
    ({"Retry-After":"45"},"等待 45 秒"),
    ({},"未确认是否限流"),
])
def test_403_diagnostics(headers, expected):
    from urllib.error import HTTPError
    from core.github import GitHubAPI, GitHubError

    class Opener:
        def open(self,*args,**kwargs):
            raise HTTPError("url",403,"secret",headers,None)

    with pytest.raises(GitHubError) as err:
        GitHubAPI(opener=Opener()).get_issue("a/b",31)
    assert expected in str(err.value) and "secret" not in str(err.value)
