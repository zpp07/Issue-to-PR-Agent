import json
import zipfile

import pytest

from benchmark.formal_protocol_audit import audit
from benchmark.protocol import canonical_hash, prompt_digest, sha256_bytes


def test_protocol_audit_finds_archive_drift_and_tampered_protocol(tmp_path):
    source = b"print('baseline')\n"
    protocol = {"code": {"core\\agent.py": sha256_bytes(source)}, "head": "head", "model": "model"}
    protocol_id = canonical_hash(protocol)
    rows = []
    for n in range(27):
        batch = tmp_path / str(n)
        (batch / "runs").mkdir(parents=True)
        (batch / "runs" / f"protocol-{protocol_id}.json").write_text(json.dumps(protocol))
        rows.append({"instance": str(n), "batch": str(batch), "protocol_sha256": protocol_id})
    audit_path = tmp_path / "audit.json"
    audit_path.write_text(json.dumps(rows))
    config = {"code_hashes": protocol["code"], "head": "head", "model": "model",
              "prompts": {"planner": {**prompt_digest("plan"), "text": "plan"}}, "tool_schemas": {}}
    archive = tmp_path / "source.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("baseline-config.json", json.dumps(config))
        z.writestr("core/agent.py", source)
    result = audit(audit_path, archive)
    assert result["archive_mismatched"] == []
    assert result["archived_prompt_hash_checks"] == {"planner": True}
    assert list(result["code_group_counts"].values()) == [27]
    path = tmp_path / "0" / "runs" / f"protocol-{protocol_id}.json"
    path.write_text(json.dumps(protocol | {"model": "different"}))
    with pytest.raises(ValueError, match="protocol hash mismatch"):
        audit(audit_path, archive)
