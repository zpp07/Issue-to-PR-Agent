"""Regression checks for test conflicts and bounded planning context."""
from types import SimpleNamespace as NS

import pytest

from core import quick_quality
from core.quick_oracle import conflict_brief, new_tests
from core.quick_recovery import diagnose
from core.quick_triage import route


def added(body):
    header = ("diff --git a/tests/test_new.py b/tests/test_new.py\n"
              "new file mode 100644\n--- /dev/null\n+++ b/tests/test_new.py\n"
              "@@ -0,0 +1,6 @@\n")
    return NS(paths=("tests/test_new.py",), tree="tested", diff=header + "".join(
        "+" + line + "\n" for line in body.splitlines()))


TEST = """def setup_case():
    return [10, 20]

def test_index():
    values = setup_case()
    assert values[2] == 20
"""
LOG = "FAILED tests/test_new.py::test_index - IndexError\n"


def test_conflicts_are_bounded_by_immutable_diff_and_public_failure_count():
    patch = added(TEST)
    tests = new_tests(patch)
    counts = dict(public_exit=1, repro_exit=0, passed=4, failed=1)
    for changes in (dict(repro_exit=1), dict(public_exit=124), dict(failed=2), dict(passed=None)):
        assert not conflict_brief(tests, {**counts, **changes}, LOG)
    assert not conflict_brief(tests, counts, "FAILED ../../untrusted.py::test_index\n")
    assert not conflict_brief(tests, counts, LOG + "FAILED tests/test_old.py::test_index\n")
    patch.diff = patch.diff.replace("--- /dev/null", "--- a/tests/test_new.py")
    assert not new_tests(patch)
    brief = conflict_brief(tests, counts, LOG)
    assert "return [10, 20]" in brief and "values[2]" in brief
    assert counts["new_test_failures"] == ["tests/test_new.py::test_index"]


@pytest.mark.parametrize("replacement,passed,allowed", [
    ("assert values[1] == 20", 5, True),
    ("assert values[1] == 20", 4, False),
    ("assert True", 5, False),
    ("pass", 5, False),
    (None, 5, False),
])
def test_repair_requires_real_recheck_and_keeps_the_test(tmp_path, monkeypatch, replacement, passed, allowed):
    summary = dict(adaptive=True, round_limit=2, baseline_collected=4, repro_sha256="frozen")
    q = quick_quality.Quality(tmp_path, summary, None, NS(image="img"), "base")
    q.repro = b"frozen"

    def probe(root, tree, folder):
        (folder / "repro.log").write_text("passed")
        return dict(exit_code=0, snapshot_unchanged=True, runner_image_id="img",
                    repro_sha256="frozen", junit={"cases": 1})

    monkeypatch.setattr(q, "probe", probe)
    monkeypatch.setattr(quick_quality, "git_run", lambda *a: NS(stdout=""))
    ev = dict(runner_image_id="img", observed_counts=dict(collected=5, passed=4, failed=1))
    code, _ = q.checkpoint(tmp_path, added(TEST), 1, LOG, ev)
    assert code == 1 and "values[2]" in q.revision_evidence
    assert "test_new.py::test_index" in diagnose(summary)
    repair = added(TEST.replace("assert values[2] == 20", replacement)) if replacement else added("")
    repair.tree = "rechecked"
    ev = dict(runner_image_id="img", junit=dict(collected=5, passed=passed, failed=0))
    code, log = q.checkpoint(tmp_path, repair, 0, "ok", ev)
    assert (code == 0) is allowed
    assert "test_new.py::test_index" in log
    assert (summary["rounds"][-1]["level"] == "L3") is allowed


@pytest.mark.parametrize("title", ["Group.find fails", "Group find fails"])
def test_method_hint_resolves_qualified_calls_only(tmp_path, title):
    module = tmp_path / "mod.py"
    source = '''class Group:
    def find(self, key):
        """''' + "long docs\n" * 450 + '''"""
        return self._lookup(key)
    def _lookup(self, key):
        return key + 1

class Other:
    def find(self, key):
        return "wrong class"
'''
    module.write_text(source)
    summary = dict(mode="economy", smart=True, adaptive=True, automatic_focus=True, repro_sha256="r",
                   admission=dict(kind="缺陷", stack="python", criteria=[], warnings=[]),
                   triage=dict(sources=[dict(path="mod.py", symbols={"Group": 1, "find": 460})],
                               covered_sources=["mod.py"], tests={"test_mod.py": "ok"}))
    repro = b"assert Group().find(1) == 2"
    path, symbol, code = route(tmp_path, dict(title=title), summary, repro)
    assert (path, symbol) == ("mod.py", "Group.find")
    assert "return key + 1" in code and len(code) <= 3000 and "wrong class" not in code
    assert not route(tmp_path, dict(title=title+" permission"), summary, repro)
    assert not route(tmp_path, dict(title=title), summary, b"assert unrelated(1)")
    module.write_text(source + source)
    assert not route(tmp_path, dict(title=title), summary, repro)
