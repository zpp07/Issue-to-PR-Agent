"""Audit recorded protocol fields and archived baseline source bytes."""
import argparse
from collections import Counter
import json
from pathlib import Path
import zipfile

from benchmark.protocol import canonical_hash, file_sha256, prompt_digest, sha256_bytes


def audit(audit_path, archive_path):
    rows = json.loads(audit_path.read_text(encoding="utf-8"))
    if len(rows) != 27 or len({row["instance"] for row in rows}) != 27:
        raise ValueError("Expected 27 distinct cases")
    protocols = []
    for row in rows:
        path = Path(row["batch"]) / "runs" / f"protocol-{row['protocol_sha256']}.json"
        protocol = json.loads(path.read_text(encoding="utf-8"))
        if canonical_hash(protocol) != row["protocol_sha256"]:
            raise ValueError(f"Recorded protocol hash mismatch: {row['instance']}")
        protocols.append(protocol)
    keys = set().union(*(set(p) for p in protocols))
    variants = {key: len({canonical_hash(p.get(key)) for p in protocols}) for key in sorted(keys)}
    code_groups = Counter(canonical_hash(protocol["code"]) for protocol in protocols)
    with zipfile.ZipFile(archive_path) as archive:
        config = json.loads(archive.read("baseline-config.json"))
        archived_files = set(archive.namelist())
        missing, mismatched = [], []
        for path, expected in protocols[0]["code"].items():
            name = path.replace("\\", "/")
            if name not in archived_files:
                missing.append(path)
            elif sha256_bytes(archive.read(name)) != expected:
                mismatched.append(path)
        prompt_checks = {
            name: prompt_digest(item["text"]) == {"sha256": item["sha256"], "chars": item["chars"]}
            for name, item in config["prompts"].items()
        }
    return {
        "audit_sha256": file_sha256(audit_path), "source_archive_sha256": file_sha256(archive_path),
        "count": len(rows), "protocol_field_variant_counts": variants,
        "code_group_counts": dict(code_groups), "archived_code_files": len(protocols[0]["code"]),
        "archive_missing": missing, "archive_mismatched": mismatched,
        "archive_config_code_matches": config["code_hashes"] == protocols[0]["code"],
        "archive_config_head_matches": config["head"] == protocols[0]["head"],
        "archive_config_model_matches": config["model"] == protocols[0]["model"],
        "archived_prompt_hash_checks": prompt_checks,
        "archived_tool_schemas_sha256": canonical_hash(config["tool_schemas"]),
        "note": "Prompt and schema archive checks do not establish per-request input transcripts.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.write_text(json.dumps(audit(args.audit, args.archive), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
