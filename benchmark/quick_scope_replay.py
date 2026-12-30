"""Replay test selection on original public issue text and exact cached commits.

No candidate, execution trace, patch, test outcome or private label enters selection.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time

from core.quick_cache import restore
from core.quick_cli import issue_ref
from core.quick_environment import discover
from core.quick_inputs import read_issue_snapshot, focused_environment
from core.quick_triage import analyze


def replay(root, key):
    if not re.fullmatch("[0-9a-f]{12}", key):
        raise ValueError("invalid job id")
    folder = root / key
    result = json.loads((folder/"result.json").read_bytes())
    repo, number = issue_ref(result["issue"])
    base = result["base_commit"]
    if not re.fullmatch("[a-f0-9]{40}", base):
        raise ValueError("invalid base")
    snapshot = folder/"issue.json"
    if sha256(snapshot.read_bytes()).hexdigest() != result["issue_sha256"]:
        raise ValueError("issue digest mismatch")
    issue = read_issue_snapshot(snapshot,repo,number)
    pack = root/".repo-cache"/(sha256(repo.lower().encode()).hexdigest()+"-"+base+".pack")
    if pack.resolve() != pack or not pack.is_file():
        raise ValueError("missing cached base")
    with TemporaryDirectory(dir=root, prefix="replay-") as scratch:
        checkout = restore(pack,Path(scratch),f"https://github.com/{repo}.git",base,"replay")
        env = discover(checkout,result["environment"]["python"])
        start = time.monotonic()
        info = analyze(checkout,env,issue)
        selection = list(info["tests"])
        focused = 1 <= len(selection) <= 20
        if focused:
            focused_environment(env,checkout,selection)
        return dict(task=key,issue=result["issue"],base=base,issue_sha256=result["issue_sha256"],
                    seconds=round(time.monotonic()-start,3),scope="focused" if focused else "default",
                    paths=selection if focused else env.tests,info=info)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jobs", nargs="+")
    parser.add_argument("--root",type=Path,default=Path(".local/issue2pr"))
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    rows = []
    for key in args.jobs:
        try:
            rows.append(replay(args.root.resolve(),key))
        except (OSError,KeyError,ValueError,RuntimeError) as error:
            rows.append(dict(task=key,error=type(error).__name__,detail=str(error)[:160]))
    with args.output.open("x",encoding="utf8") as out:
        json.dump(dict(method="public-static-v2",rows=rows),out,ensure_ascii=False,indent=2)
    for row in rows:
        print(row["task"],row.get("issue"),row.get("scope"),row.get("paths",[])[:5],row.get("detail",""))
    return int(any("error" in row for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
