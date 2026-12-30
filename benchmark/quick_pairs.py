"""Offline descriptive comparison of two pre-registered arms. No execution or scoring."""
import argparse
import json
import math
from pathlib import Path
import re
from statistics import median


def compare(manifest, records):
    arms = manifest["arms"]
    if len(arms) != 2 or len(set(arms)) != 2:
        raise ValueError("需要两个不同组")
    cases = {}
    for row in manifest["tasks"]:
        if row["issue"] in cases or not re.fullmatch("[0-9a-f]{40}",row["base_commit"]):
            raise ValueError("重复任务或提交无效")
        for key in ("issue_sha256","protocol_sha256","evaluator_sha256"):
            if not re.fullmatch("[0-9a-f]{64}",row[key]):
                raise ValueError("缺少冻结摘要")
        cases[row["issue"]] = row
    if not cases:
        raise ValueError("任务集为空")
    pairs = {issue:{} for issue in cases}
    for row in records:
        issue, arm = row["issue"], row["arm"]
        if issue not in cases or arm not in arms or arm in pairs[issue]:
            raise ValueError("任务或组未注册，或存在重复结果")
        if any(row.get(k)!=v for k,v in cases[issue].items()):
            raise ValueError("两组须遵循相同基线、题面、预算协议及评分器")
        if row["independent"] not in ("passed","failed","blocked","not_executed"):
            raise ValueError("缺少独立评分状态")
        if not re.fullmatch("[0-9a-f]{64}",row["evidence_sha256"]):
            raise ValueError("缺少运行证据摘要")
        for k in ("seconds","cost_rmb","tokens"):
            v = row.get(k)
            if v is not None and (type(v) not in (int,float) or not math.isfinite(v) or v<0):
                raise ValueError("非法用量")
        pairs[issue][arm] = row
    summary = {}
    for arm in arms:
        rows = [pair[arm] for pair in pairs.values() if arm in pair]
        costs = [r["cost_rmb"] for r in rows if r.get("cost_rmb") is not None]
        times = [r["seconds"] for r in rows if r.get("seconds") is not None]
        summary[arm] = dict(registered=len(cases),missing=len(cases)-len(rows),
                            outcomes={k:sum(r["independent"]==k for r in rows)
                                      for k in ("passed","failed","blocked","not_executed")},
                            total_cost_rmb=sum(costs) if len(costs)==len(cases) else None,
                            median_seconds=median(times) if len(times)==len(cases) else None)
    return dict(complete=all(len(p)==2 for p in pairs.values()),summary=summary,pairs=pairs,
                caveat="按提供的记录核对字段，未独立验证外部账单或执行评分。待审状态不计为通过。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest",type=Path)
    parser.add_argument("records",type=Path)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    result = compare(json.loads(args.manifest.read_bytes()),[
        json.loads(s) for s in args.records.read_text(encoding="utf-8-sig").splitlines() if s.strip()])
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2)
    return 0 if result["complete"] else 1


if __name__=="__main__":
    raise SystemExit(main())
