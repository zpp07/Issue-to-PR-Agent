"""Archive and restore pinned campaign runner images without changing the Docker data root."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

from benchmark.product_runner import write_json
from benchmark.protocol import file_sha256

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
OWNED_TAG = re.compile(r"issue-to-pr-formal:swe-rebench-[a-z0-9-]+")


def inspect(reference):
    result = subprocess.run(["docker", "image", "inspect", reference],
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    if result.returncode:
        if re.search(r"no such image|image .* not found", result.stderr, re.IGNORECASE):
            return None
        result.check_returncode()
    image, = json.loads(result.stdout)
    return image


def paths(store, identity):
    if not DIGEST.fullmatch(identity):
        raise ValueError("Expected a pinned Docker image ID")
    return store / f"{identity[7:]}.tar", store / f"{identity[7:]}.json"


def evidence(store, identity):
    archive, record = paths(store, identity)
    row = json.loads(record.read_text(encoding="utf-8"))
    if (row["image_id"] != identity or not OWNED_TAG.fullmatch(row["tag"])
            or archive.stat().st_size != row["bytes"] or file_sha256(archive) != row["archive_sha256"]):
        raise ValueError(f"Archived image evidence mismatch: {identity}")
    return archive, row


def archive_image(store, identity, tag):
    if not OWNED_TAG.fullmatch(tag):
        raise ValueError("Only campaign-derived image tags may be archived")
    archive, record = paths(store, identity)
    if archive.exists() or record.exists():
        _, row = evidence(store, identity)
        if row["tag"] != tag:
            raise ValueError("Existing archive belongs to another tag")
        return row
    image = inspect(tag)
    if image is None or image["Id"] != identity:
        raise ValueError(f"Image tag no longer points at the attested ID: {tag}")
    store.mkdir(parents=True, exist_ok=True)
    scratch = archive.with_suffix(".partial")
    with scratch.open("xb") as output:
        subprocess.run(["docker", "image", "save", tag], stdout=output, check=True, timeout=1800)
    image_after = inspect(tag)
    if image_after is None or image_after["Id"] != identity:
        raise ValueError(f"Image tag changed during archive: {tag}")
    row = {"image_id": identity, "tag": tag, "bytes": scratch.stat().st_size,
           "archive_sha256": file_sha256(scratch)}
    scratch.rename(archive)
    write_json(record, row)
    return row


def restore_image(store, identity):
    current = inspect(identity)
    if current and current["Id"] == identity:
        return False
    archive, row = evidence(store, identity)
    tagged = inspect(row["tag"])
    if tagged and tagged["Id"] != identity:
        raise ValueError(f"Archive tag belongs to a different local image: {row['tag']}")
    subprocess.run(["docker", "image", "load", "--input", str(archive)],
                   check=True, timeout=1800)
    loaded = inspect(row["tag"])
    if loaded is None or loaded["Id"] != identity:
        raise ValueError(f"Docker restored a different image ID: {row['tag']}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("archive", "verify", "restore"))
    parser.add_argument("store", type=Path)
    parser.add_argument("identity")
    parser.add_argument("--tag")
    args = parser.parse_args()
    if args.action == "archive":
        if args.tag is None:
            parser.error("archive requires --tag")
        print(json.dumps(archive_image(args.store, args.identity, args.tag)))
    elif args.action == "verify":
        print(json.dumps(evidence(args.store, args.identity)[1]))
    else:
        print(json.dumps({"image_id": args.identity, "restored": restore_image(args.store, args.identity)}))


if __name__ == "__main__":
    main()
