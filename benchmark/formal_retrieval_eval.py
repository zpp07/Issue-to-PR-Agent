"""Evaluate initial file retrieval without exposing private labels to the rankers."""
import argparse
from pathlib import Path
from statistics import mean
from time import perf_counter

from benchmark.evaluator import diff_paths, retrieval_metrics
from benchmark.formal50_campaign import attested_rows
from benchmark.product_runner import write_json
from core.search import HybridCodeSearch, _cosine, _normalize


def rank_files(index, query):
    started = perf_counter()
    lexical = index.bm25.scores(query)
    lexical_time = perf_counter() - started
    started = perf_counter()
    vector = index.encoder.encode([query])[0]
    dense = [_cosine(vector, item) for item in index.vectors]
    dense_time = perf_counter() - started
    started = perf_counter()
    hybrid = [0.65 * a + 0.35 * b for a, b in zip(_normalize(lexical), _normalize(dense))]
    hybrid_time = perf_counter() - started
    modes = {
        "bm25": (lexical, lexical_time),
        "hash_dense": (dense, dense_time),
        "hybrid": (hybrid, lexical_time + dense_time + hybrid_time),
    }
    results = {}
    for name, (scores, elapsed) in modes.items():
        started = perf_counter()
        order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
        paths = list(dict.fromkeys(index.chunks[i].path for i in order))[:10]
        results[name] = {"paths": paths, "seconds": elapsed + perf_counter() - started}
    started = perf_counter()
    hits = index.search(query, top_k=10, candidate_k=20)
    results["hybrid_lexical_rerank"] = {
        "paths": list(dict.fromkeys(hit.chunk.path for hit in hits)),
        "seconds": perf_counter() - started,
    }
    return results


def evaluate(batches):
    traces = {snapshot.name: batch / "runs" / snapshot.name / "trace.jsonl"
              for batch in batches for snapshot in (batch / "public/snapshots").iterdir()}
    rows = []
    for task, case, _, snapshot in attested_rows(batches, require_full=False):
        started = perf_counter()
        index = HybridCodeSearch(snapshot)
        build_seconds = perf_counter() - started
        rankings = rank_files(index, task["issue"])
        gold = diff_paths(snapshot, case.gold_patch)
        trace = traces[task["instance_id"]]
        candidate = trace.with_name("diff")
        patch = candidate.read_text(encoding="utf-8") if candidate.is_file() else ""
        edited = diff_paths(snapshot, patch) if patch.strip() else []
        for metrics in rankings.values():
            paths = metrics["paths"]
            metrics["reciprocal_rank_at_10"] = next((1 / i for i, path in enumerate(paths, 1) if path in gold), 0)
            for k in (1, 3, 5, 10):
                common = gold.intersection(paths[:k])
                metrics[f"file_hit_at_{k}"] = bool(common)
                metrics[f"recall_at_{k}"] = len(common) / len(gold)
        rows.append({
            "instance": task["instance_id"], "gold_count": len(gold), "chunks": len(index.chunks),
            "shared_index_seconds": build_seconds, "initial": rankings,
            "dynamic": retrieval_metrics(trace, gold, edited),
        })
    summary = {
        mode: {key: mean(row["initial"][mode][key] for row in rows)
               for key in metrics if key != "paths"}
        for mode, metrics in rows[0]["initial"].items()
    }
    return {"summary": summary, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("batches", type=Path, nargs="+")
    args = parser.parse_args()
    write_json(args.output, evaluate(args.batches))


if __name__ == "__main__":
    main()
