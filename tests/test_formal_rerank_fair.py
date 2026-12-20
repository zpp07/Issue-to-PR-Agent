from types import SimpleNamespace

from benchmark.formal_rerank_fair import metrics, rank_pool


def test_reranking_preserves_file_pool_and_deduplicates_before_top_k():
    index = SimpleNamespace(
        chunks=[SimpleNamespace(path=p) for p in ("a.py", "a.py", "b.py", "c.py")],
        documents=["a first", "a second", "b", "c"],
        bm25=SimpleNamespace(scores=lambda query: [10, 9, 8, 7]),
        encoder=SimpleNamespace(encode=lambda texts: [[1.0]]),
        vectors=[[1.0], [1.0], [1.0], [1.0]],
        reranker=SimpleNamespace(score=lambda query, documents: [0, 0, 1]),
    )
    result = rank_pool(index, "bug", candidate_files=3, top_k=2)
    assert result["pool"] == ["a.py", "b.py", "c.py"]
    assert result["initial"] == ["a.py", "b.py"]
    assert result["reranked"][0] == "c.py"
    assert len(set(result["reranked"])) == 2
    assert set(result["initial"]).issubset(result["pool"])
    assert set(result["reranked"]).issubset(result["pool"])
    assert metrics(result["reranked"], {"c.py"})["hit_at_1"] is True
