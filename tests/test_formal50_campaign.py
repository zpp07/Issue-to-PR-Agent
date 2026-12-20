import pytest

from benchmark import formal50_campaign as campaign
from benchmark.p0_meter import Ledger
from benchmark.product_runner import snapshot_digest, write_json
from benchmark.protocol import canonical_hash
from benchmark.real_cases import RealCase, write_jsonl


def intake(directory, repo, instance):
    case = RealCase("fixture", instance, repo, "a" * 40, "Preserve ordering", "", "",
                    (), (), "", "", (), (), 0, "")
    public = directory / "public"
    private = directory / "private"
    snapshot = public / "snapshots" / instance
    snapshot.mkdir(parents=True)
    private.mkdir()
    (snapshot / "test_order.py").write_text("def test_order(): pass\n", encoding="utf-8")
    row = {"instance_id": instance, "repo": repo, "base_commit": case.base_commit, "issue": case.issue,
           "snapshot_sha256": snapshot_digest(snapshot), "image_id": "sha256:" + "a" * 64,
           "public_test_paths": ["test_order.py"]}
    proof = {"id": instance, "upstream_base": case.base_commit, "image_id": row["image_id"],
             "snapshot_sha256": row["snapshot_sha256"], "public_test_paths": row["public_test_paths"],
             "private_case_sha256": canonical_hash(case.to_dict()),
             "public_issue_sha256": canonical_hash(row["issue"]),
             "reference_public": {"exit_code": 0},
             "baseline": {"baseline_failure_observed": True, "pass_to_pass": True},
             "gold": {"resolved": True}}
    write_json(public / "tasks.json", {"schema": 1, "tasks": [row]})
    write_json(private / "attestations.json", [proof])
    write_jsonl([case], private / "cases.jsonl")
    return directory


def test_refuses_short_duplicate_or_diagnostic_cohort(tmp_path):
    first = intake(tmp_path / "first", "example/alpha", "example__alpha-1")
    duplicate = intake(tmp_path / "second", "Example/Alpha", "Example__Alpha-2")
    diagnostic = intake(tmp_path / "third", "ASFHyP3/hyp3-sdk", "ASFHyP3__hyp3-sdk-53")
    with pytest.raises(ValueError, match="found 1"):
        campaign.attested_rows([first])
    with pytest.raises(ValueError, match="duplicate"):
        campaign.attested_rows([first, duplicate])
    with pytest.raises(ValueError, match="Diagnostic"):
        campaign.attested_rows([diagnostic])


def test_collect_counts_only_reviewed_attestations_in_frozen_order(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "TARGET", 2)
    alpha = intake(tmp_path / "formal50-a-intake", "example/alpha", "example__alpha-1")
    beta = intake(tmp_path / "formal50-b-intake", "example/beta", "example__beta-1")
    intake(tmp_path / "formal50-other-intake", "example/other", "example__other-1")
    ordering = ["example__beta-1", "example__missing-1", "example__alpha-1"]
    assert campaign.collect_sources(tmp_path, ordering) == [beta, alpha]
    assert campaign.collect_sources(tmp_path, ordering[:2]) == [beta]
    with pytest.raises(ValueError, match="duplicate instance"):
        campaign.collect_sources(tmp_path, [ordering[0], ordering[0]])


def test_freezes_verified_inputs_and_rejects_drift(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "TARGET", 2)
    monkeypatch.setattr(campaign, "MAX_RUNS", 1)
    sources = [intake(tmp_path / name, f"example/{name}", f"example__{name}-1") for name in ("alpha", "beta")]
    prior = tmp_path / "past.sqlite3"
    Ledger(prior)
    root = tmp_path / "campaign"
    campaign.freeze(root, sources, prior)
    batches, checked_prior = campaign.checked_campaign(root)
    assert checked_prior == prior
    assert [batch.name for batch, _ in batches] == ["batch-01", "batch-02"]
    (root / "active.lock").touch()
    with pytest.raises(FileExistsError):
        campaign.run_all(root)
    proof = root / "batch-02/private/attestations.json"
    proof.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="Frozen input"):
        campaign.checked_campaign(root)


def test_chains_ledgers_and_does_not_repeat_completed_batches(tmp_path, monkeypatch):
    monkeypatch.setattr(campaign, "TARGET", 2)
    monkeypatch.setattr(campaign, "MAX_RUNS", 1)
    sources = [intake(tmp_path / name, f"example/{name}", f"example__{name}-1") for name in ("alpha", "beta")]
    previous = tmp_path / "past.sqlite3"
    Ledger(previous)
    root = tmp_path / "campaign"
    campaign.freeze(root, sources, previous)
    paid_calls = []

    def substitute(module, args, log):
        public = args[0] if module == "benchmark.product_runner" else args[1]
        instance = campaign.load_public(public)[0]["instance_id"]
        if module == "benchmark.product_runner":
            args[1].mkdir()
            ledger = Ledger(args[1] / "batch.sqlite3")
            prior = campaign.historical_usage(args[-1])
            ledger.reserve_prior_usage(prior["ledger_sha256"], prior["tokens"])
            ledger.claim(instance, "fixture")
            call = ledger.begin_call(instance, "planner")
            ledger.end_call(call, status="ok", tokens=2, seconds=1)
            ledger.finish(instance, {"outcome": "awaiting_diff_approval"})
            paid_calls.append((instance, args[-1]))
        else:
            write_json(args[2] / f"{instance}.score.json", {"resolved": True})

    monkeypatch.setattr(campaign, "run_module", substitute)
    real_run = campaign.subprocess.run

    def intercept_report(command, *args, **kwargs):
        if "benchmark.formal_metrics" not in command:
            return real_run(command, *args, **kwargs)

    monkeypatch.setattr(campaign.subprocess, "run", intercept_report)
    campaign.run_all(root)
    campaign.run_all(root)
    assert paid_calls == [("example__alpha-1", previous),
                          ("example__beta-1", root / "batch-01/runs/batch.sqlite3")]
    assert campaign.read_json(root / "budget.json")["campaign"]["campaign_known_tokens"] == 4
