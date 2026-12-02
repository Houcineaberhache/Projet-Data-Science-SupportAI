"""Compare candidate embedding models, and BM25, on the dev question set.

    python -m ml.retrieval.benchmark_embeddings --warmup
        -> download the models and measure size, speed and truncation (no dev set needed)
    python -m ml.retrieval.benchmark_embeddings
        -> full comparison (needs ml/retrieval/evaluation/dev_set.jsonl)
    python -m ml.retrieval.benchmark_embeddings --models minilm e5-base bge-m3 --show-failures

Relevance is judged at doc_id level (see evaluation/metrics.py).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .bm25_retriever import BM25Retriever
from .config import ROOT
from .data_loader import load_chunks
from .embedding_models import CANDIDATES, encode_passages, encode_queries, chunk_text, load_model
from .evaluation.metrics import summarize, unique
from .models import Chunk

DEV_SET = ROOT / "ml" / "retrieval" / "evaluation" / "dev_set.jsonl"
RESULTS_CSV = ROOT / "experiments" / "retrieval" / "embedding_benchmark.csv"

DEFAULT_MODELS = ["minilm", "e5-small", "e5-base"]  # bge-m3 is large: ask for it explicitly
RETRIEVE_TOP = 30  # chunks retrieved per question before collapsing to documents

SAMPLE_QUERIES = [
    "How can I return my headphones?",
    "Comment suivre ma commande ?",
    "How long is the warranty?",
    "Quels sont les modes de paiement ?",
]


def load_dev_set(path: Path = DEV_SET) -> list[dict[str, Any]]:
    items = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                item = json.loads(line)
                if item["language"] not in ("fr", "en") or not item["relevant_doc_ids"]:
                    raise ValueError(f"bad dev set item: {item.get('qid')}")
                items.append(item)
    return items


def truncated_share(model, spec: dict[str, str], chunks: list[Chunk]) -> float:
    """Percentage of chunks longer than the model's maximum sequence length."""
    texts = [spec["passage_prefix"] + chunk_text(c) for c in chunks]
    lengths = [len(ids) for ids in model.tokenizer(texts)["input_ids"]]
    return 100.0 * sum(n > model.max_seq_length for n in lengths) / len(lengths)


def query_latency_ms(model, spec: dict[str, str], questions: list[str], n: int = 15) -> float:
    """Average time to embed ONE query (what the API does for each request)."""
    sample = (questions or SAMPLE_QUERIES)[:n]
    encode_queries(model, spec, sample[:1])  # warm-up
    start = time.perf_counter()
    for q in sample:
        encode_queries(model, spec, [q])
    return 1000.0 * (time.perf_counter() - start) / len(sample)


def rank_dense(chunks: list[Chunk], corpus_emb: np.ndarray, query_emb: np.ndarray,
               language: str, top: int = RETRIEVE_TOP) -> list[str]:
    """doc_ids of the best chunks (same language as the query), best first."""
    idx = [i for i, c in enumerate(chunks) if c.language == language]
    sims = corpus_emb[idx] @ query_emb  # embeddings are normalized: dot product = cosine
    order = np.argsort(-sims)[:top]
    return [chunks[idx[j]].doc_id for j in order]


def score_rankings(dev: list[dict[str, Any]], rankings: list[list[str]]) -> dict[str, float]:
    relevants = [set(item["relevant_doc_ids"]) for item in dev]
    row = summarize(rankings, relevants)
    for lang in ("en", "fr"):
        idx = [i for i, item in enumerate(dev) if item["language"] == lang]
        if idx:
            per_lang = summarize([rankings[i] for i in idx], [relevants[i] for i in idx])
            row[f"mrr_{lang}"] = per_lang["mrr"]
            row[f"hit@1_{lang}"] = per_lang["hit@1"]
    return row


def bench_bm25(chunks: list[Chunk], dev: list[dict[str, Any]]) -> dict[str, Any]:
    retriever = BM25Retriever(chunks)
    rankings = [
        [r.chunk.doc_id for r in retriever.search(item["question"], top_k=RETRIEVE_TOP, language=item["language"])]
        for item in dev
    ]
    sample = dev[:15]
    start = time.perf_counter()
    for item in sample:
        retriever.search(item["question"], top_k=5, language=item["language"])
    ms = 1000.0 * (time.perf_counter() - start) / max(len(sample), 1)
    return {"model": "bm25 (baseline)", "query_ms": ms, **score_rankings(dev, rankings),
            "_rankings": rankings}


def bench_model(key: str, chunks: list[Chunk], dev: Optional[list[dict[str, Any]]]) -> dict[str, Any]:
    spec = CANDIDATES[key]
    print(f"\n--- {key}: {spec['name']}")
    model, spec = load_model(key)

    corpus_emb, encode_seconds = encode_passages(model, spec, chunks)
    row: dict[str, Any] = {
        "model": key,
        "params_m": round(sum(p.numel() for p in model.parameters()) / 1e6),
        "dims": int(corpus_emb.shape[1]),
        "max_seq": int(model.max_seq_length),
        "truncated_pct": round(truncated_share(model, spec, chunks), 1),
        "encode_s": None if encode_seconds is None else round(encode_seconds, 1),
    }
    questions = [item["question"] for item in dev] if dev else []
    row["query_ms"] = round(query_latency_ms(model, spec, questions), 1)

    if dev:
        q_emb = encode_queries(model, spec, questions)
        rankings = [rank_dense(chunks, corpus_emb, q_emb[i], item["language"])
                    for i, item in enumerate(dev)]
        row.update(score_rankings(dev, rankings))
        row["_rankings"] = rankings  # kept for --show-failures, not saved to the CSV
    return row


def run_benchmark(chunks: list[Chunk], dev: Optional[list[dict[str, Any]]],
                  model_keys: list[str]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if dev:
        rows.append(bench_bm25(chunks, dev))
    for key in model_keys:
        rows.append(bench_model(key, chunks, dev))
    return rows


def print_table(rows: list[dict[str, Any]]) -> None:
    columns = ["model", "params_m", "dims", "max_seq", "truncated_pct", "encode_s", "query_ms",
               "mrr", "hit@1", "hit@3", "hit@5", "recall@5", "mrr_en", "mrr_fr"]
    columns = [c for c in columns if any(c in r for r in rows)]

    def fmt(col: str, v: Any) -> str:
        if v is None:
            return "-"
        if col.startswith(("mrr", "hit", "recall", "precision")):
            return f"{v:.3f}"
        if isinstance(v, float):
            return f"{v:.1f}"
        return str(v)

    table = [columns] + [[fmt(c, r.get(c)) for c in columns] for r in rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(columns))]
    print()
    for row in table:
        print("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def print_failures(rows: list[dict[str, Any]], dev: list[dict[str, Any]], cutoff: int = 3) -> None:
    """List the questions whose first relevant document is not in the top `cutoff`."""
    for row in rows:
        rankings = row.get("_rankings")
        if not rankings:
            continue
        failed = []
        for item, ranked in zip(dev, rankings):
            docs = unique(ranked)
            relevant = set(item["relevant_doc_ids"])
            position = next((i for i, d in enumerate(docs, 1) if d in relevant), None)
            if position is None or position > cutoff:
                failed.append((item, position, docs[:3]))
        print(f"\n== {row['model']}: {len(failed)} question(s) with no relevant document in the top {cutoff}")
        for item, position, top in failed:
            print(f"  {item['qid']:7} first relevant at: {position or '-'}  expected={item['relevant_doc_ids']}  got={top}")
            print(f"          {item['question']}")


def save_csv(rows: list[dict[str, Any]], path: Optional[Path] = None) -> None:
    path = path or RESULTS_CSV
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = sorted({c for r in rows for c in r if not c.startswith("_")}, key=lambda c: (c != "model", c))
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nsaved: {path}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS, choices=sorted(CANDIDATES))
    parser.add_argument("--show-failures", action="store_true",
                        help="list the questions each system gets wrong (error analysis)")
    parser.add_argument("--warmup", action="store_true",
                        help="only measure size/speed/truncation, no dev set needed")
    args = parser.parse_args()

    chunks, report = load_chunks(strict=False)
    print(report)

    dev = None
    if not args.warmup:
        if not DEV_SET.exists():
            sys.exit(f"dev set not found: {DEV_SET}\nRun with --warmup, or create the dev set first.")
        dev = load_dev_set()
        print(f"dev set: {len(dev)} questions")

    rows = run_benchmark(chunks, dev, args.models)
    print_table(rows)
    if dev and args.show_failures:
        print_failures(rows, dev)
    if dev:
        save_csv(rows)


if __name__ == "__main__":
    main()
