"""Tests for comparing no-RAG, BM25-RAG, and vector-RAG configurations."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import httpx
import pytest

from ml.rag.compare_rag import (
    QUESTION_CSV_FIELDS,
    SUMMARY_CSV_FIELDS,
    _compute_record_metrics,
    main as compare_rag_main,
    run_rag_comparison,
)
from ml.rag.config import ProviderConfig
from ml.rag.llm_client import GenerationSettings, OpenAICompatibleLLMClient
from ml.rag.retriever_client import HttpRetrieverClient


def _mock_http_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def _write_sample_questions(path: Path) -> None:
    rows = [
        {
            "qid": "Q01_en",
            "language": "en",
            "question": "How many days do I have to return a product?",
            "relevant_doc_ids": ["FAQ-04", "POL-01"],
            "intent": "return_request",
        },
        {
            "qid": "Q02_fr",
            "language": "fr",
            "question": "Quels sont les frais de retour pour changement d'avis ?",
            "relevant_doc_ids": ["POL-01"],
            "intent": "return_request",
        },
    ]
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )

def test_claim_grounding_rate_excludes_non_factual_transition() -> None:
    class FakeClaimAttribution:
        def __init__(self, claim: str, is_grounded: bool) -> None:
            self.claim = claim
            self.is_grounded = is_grounded

    claims = [
        FakeClaimAttribution(
            "The laptop must be returned in its original packaging.",
            True,
        ),
        FakeClaimAttribution(
            "The return request must be validated.",
            True,
        ),
        FakeClaimAttribution(
            "These steps will guide you through the return process.",
            False,
        ),
    ]

    metrics = _compute_record_metrics(
        relevant_doc_ids=["PRO-02"],
        retrieved_doc_ids=["PRO-02"],
        cited_doc_ids=["PRO-02"],
        is_abstained=False,
        answer="The return process is described in the guide.",
        claim_attributions=claims,
        error=None,
    )

    assert metrics["total_claims"] == 2
    assert metrics["grounded_claims"] == 2
    assert metrics["claim_grounding_rate"] == pytest.approx(1.0)
def test_compare_rag_runs_identical_questions_and_settings_across_modes(
    tmp_path: Path,
) -> None:
    questions_path = tmp_path / "questions.jsonl"
    _write_sample_questions(questions_path)

    seen_retrieval_modes: list[str] = []
    seen_llm_params: list[tuple[float, float, int, int | None, str]] = []

    def retrieval_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        mode = payload.get("mode")
        seen_retrieval_modes.append(mode)

        if mode == "bm25":
            # BM25 misses Q02_fr (returns irrelevant low-sim doc), hits Q01_en.
            if "frais" in payload["query"].casefold():
                results = [
                    {
                        "doc_name": "FAQ-02 · Livraison",
                        "doc_id": "FAQ-02",
                        "snippet": "Livraison en 2 à 4 jours.",
                        "score": 0.45,
                        "similarity": 0.72,
                        "rank": 1,
                    }
                ]
            else:
                results = [
                    {
                        "doc_name": "FAQ-04 · Returns",
                        "doc_id": "FAQ-04",
                        "snippet": "Returns accepted within 14 calendar days.",
                        "score": 0.90,
                        "similarity": 0.87,
                        "rank": 1,
                    }
                ]
        else:
            # Dense/vector hits both questions.
            if "frais" in payload["query"].casefold():
                results = [
                    {
                        "doc_name": "POL-01 · Politique de retours",
                        "doc_id": "POL-01",
                        "snippet": "Les frais de retour sont de 39 MAD.",
                        "score": 0.93,
                        "similarity": 0.89,
                        "rank": 1,
                    }
                ]
            else:
                results = [
                    {
                        "doc_name": "FAQ-04 · Returns",
                        "doc_id": "FAQ-04",
                        "snippet": "Returns accepted within 14 calendar days.",
                        "score": 0.95,
                        "similarity": 0.90,
                        "rank": 1,
                    }
                ]

        return httpx.Response(
            200,
            json={
                "query": payload["query"],
                "mode": mode,
                "language_used": "auto",
                "latency_ms": 2.0 if mode == "bm25" else 15.0,
                "results": results,
            },
        )

    def llm_handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_llm_params.append(
            (
                payload["temperature"],
                payload["top_p"],
                payload["max_tokens"],
                payload.get("seed"),
                payload["model"],
            )
        )
        user_msg = payload["messages"][1]["content"]
        if "<retrieved_evidence>" not in user_msg:
            content = "I cannot confirm exact policy rules without documentation."
        elif "NO_RETRIEVED_EVIDENCE" in user_msg:
            content = "Je ne dispose pas d'informations suffisantes."
        elif "doc_id: POL-01" in user_msg:
            content = "Les frais de retour sont de 39 MAD [POL-01]."
        else:
            content = "You have 14 calendar days to return a product [FAQ-04]."

        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-cmp",
                "model": payload["model"],
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {
                    "prompt_tokens": 100,
                    "completion_tokens": 25,
                    "total_tokens": 125,
                },
            },
        )

    provider = ProviderConfig(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="super-secret-comparison-key",
    )
    settings = GenerationSettings(
        temperature=0.0,
        top_p=1.0,
        max_tokens=768,
        seed=42,
    )

    out_dir = tmp_path / "comparison_run"
    canonical_csv = tmp_path / "rag_comparison.csv"

    with (
        HttpRetrieverClient(
            "http://localhost:8003/retrieve",
            http_client=_mock_http_client(retrieval_handler),
        ) as retriever,
        OpenAICompatibleLLMClient(
            provider,
            settings,
            http_client=_mock_http_client(llm_handler),
        ) as llm,
    ):
        result = run_rag_comparison(
            questions_path=questions_path,
            out_dir=out_dir,
            canonical_csv_path=canonical_csv,
            settings=settings,
            provider_config=provider,
            retriever=retriever,
            llm_client=llm,
        )

    assert seen_retrieval_modes == ["bm25", "bm25", "dense", "dense"]
    # All 6 LLM calls (2 questions x 3 configs) use identical settings.
    assert len(seen_llm_params) == 6
    assert set(seen_llm_params) == {(0.0, 1.0, 768, 42, "openai/gpt-oss-20b")}

    assert (out_dir / "rag_comparison.csv").is_file()
    assert canonical_csv.is_file()
    assert (out_dir / "rag_comparison_questions.csv").is_file()
    assert (out_dir / "rag_comparison_details.jsonl").is_file()
    assert (out_dir / "summary.json").is_file()
    assert (out_dir / "settings.json").is_file()

    assert "super-secret-comparison-key" not in (
        out_dir / "settings.json"
    ).read_text(encoding="utf-8")

    with canonical_csv.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))

    assert tuple(rows[0].keys()) == SUMMARY_CSV_FIELDS
    assert [r["configuration"] for r in rows] == [
        "no_rag",
        "bm25_rag",
        "vector_rag",
    ]

    by_cfg = {r["configuration"]: r for r in rows}
    assert float(by_cfg["no_rag"]["citation_rate"]) == 0.0
    assert float(by_cfg["no_rag"]["retrieval_hit_rate"]) == 0.0

    # BM25 grounded 1/2 (Q01_en), abstained on Q02_fr (similarity 0.72 < 0.80).
    assert float(by_cfg["bm25_rag"]["grounded_answer_rate"]) == pytest.approx(0.5)
    assert float(by_cfg["bm25_rag"]["abstention_rate"]) == pytest.approx(0.5)
    assert float(by_cfg["bm25_rag"]["citation_hit_rate"]) == pytest.approx(0.5)

    # Vector grounded 2/2 and hit relevant docs on both.
    assert float(by_cfg["vector_rag"]["grounded_answer_rate"]) == pytest.approx(1.0)
    assert float(by_cfg["vector_rag"]["citation_hit_rate"]) == pytest.approx(1.0)
    assert float(by_cfg["vector_rag"]["claim_grounding_rate"]) == pytest.approx(1.0)
    assert float(by_cfg["vector_rag"]["mean_retrieval_ms"]) > float(
        by_cfg["bm25_rag"]["mean_retrieval_ms"]
    )

    with (out_dir / "rag_comparison_questions.csv").open(
        encoding="utf-8", newline=""
    ) as stream:
        q_rows = list(csv.DictReader(stream))
    assert len(q_rows) == 6
    assert tuple(q_rows[0].keys()) == QUESTION_CSV_FIELDS
    assert result["summary"]["num_questions"] == 2


def test_compare_rag_dry_run_cli_and_error_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in (
        "LLM_API_KEY",
        "GROQ_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    dry_dir = tmp_path / "dry_cmp"
    canonical_guard = tmp_path / "should_not_exist.csv"

    exit_code = compare_rag_main(
        [
            "--dry-run",
            "--limit",
            "3",
            "--out-dir",
            str(dry_dir),
            "--canonical-csv",
            str(canonical_guard),
        ]
    )
    assert exit_code == 0
    assert (dry_dir / "rag_comparison.csv").is_file()
    # --dry-run must never overwrite the canonical deliverable CSV.
    assert not canonical_guard.exists()

    summary = json.loads(
        (dry_dir / "summary.json").read_text(encoding="utf-8")
    )
    assert summary["dry_run"] is True
    assert summary["num_questions"] == 3
    assert set(summary["configurations"]) == {
        "no_rag",
        "bm25_rag",
        "vector_rag",
    }
