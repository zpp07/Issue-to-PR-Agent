"""Compare reranking on the same file candidate pool in independent evaluation."""
import argparse
from statistics import mean
from time import perf_counter
from pathlib import Path

from benchmark.evaluator import diff_paths
from benchmark.formal50_campaign import attested_rows
from benchmark.product_runner import write_json
from core.search import HybridCodeSearch, _cosine, _normalize


def rank_pool(index, query, candidate_files=20, top_k=10):
    started = perf_counter()
    lexical = _normalize(index.bm25.scores(query))
    vector = index.encoder.encode([query])[0]
    dense = _normalize([_cosine(vector, item) for item in index.vectors])
    hybrid = [0.65 * a + 0.35 * b for a, b in zip(lexical, dense)]
    chunk_order = sorted(range(len(hybrid)), key=hybrid.__getitem__, reverse=True)
    pool = []
    seen = set()
    for i in chunk_order:
        path = index.chunks[i].path
        if path not in seen:
            pool.append(i)
            seen.add(path)
        if len(pool) == candidate_files:
            break
    initial = [index.chunks[i].path for i in pool[:top_k]]
    recall_seconds = perf_counter() - started
    started = perf_counter()
    rerank = _normalize(index.reranker.score(query, [index.documents[i] for i in pool]))
    final = [0.45 * hybrid[i] + 0.55 * score for i, score in zip(pool, rerank)]
    order = sorted(range(len(pool)), key=final.__getitem__, reverse=True)
    reranked = [index.chunks[pool[position]].path for position in order[:top_k]]
    return {"pool": [index.chunks[i].path for i in pool], "initial": initial,
            "reranked": reranked, "recall_seconds": recall_seconds,
            "rerank_seconds": perf_counter() - started}


def metrics(paths, gold):
    if not gold:
        raise ValueError("Cannot score an empty relevant-file set")
    values = {"mrr_at_10": next((1 / i for i, path in enumerate(paths, 1) if path in gold), 0)}
    for k in (1, 3, 5, 10):
        hits = gold.intersection(paths[:k])
        values[f"hit_at_{k}"] = bool(hits)
        values[f"recall_at_{k}"] = len(hits) / len(gold)
    return values


def evaluate(batches):
    rows = []
    for task, case, _, snapshot in attested_rows(batches, require_full=False):
        start = perf_counter()
        index = HybridCodeSearch(snapshot)
        index_seconds = perf_counter() - start
        # Ranking completes before independent gold labels are read.
        ranking = rank_pool(index, task["issue"])
        gold = diff_paths(snapshot, case.gold_patch)
        rows.append({"instance": task["instance_id"], "index_seconds": index_seconds,
                     **ranking, "initial_metrics": metrics(ranking["initial"], gold),
                     "reranked_metrics": metrics(ranking["reranked"], gold)})
    if not rows:
        raise ValueError("No evaluated cases")
    summary = {mode: {key: mean(row[mode][key] for row in rows) for key in rows[0][mode]}
               for mode in ("initial_metrics", "reranked_metrics")}
    return {"protocol": {"candidate_files": 20, "top_k": 10,
                         "pool": "hybrid_top_unique_files_best_chunk",
                         "rerank": "0.45_hybrid_plus_0.55_normalized_lexical"},
            "summary": summary, "rows": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("batches", type=Path, nargs="+")
    args = parser.parse_args()
    write_json(args.output, evaluate(args.batches))


if __name__ == "__main__":
    main()
