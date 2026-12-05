from ml.retrieval.hybrid_retriever import HybridRetriever
from ml.retrieval.models import Chunk
from ml.retrieval.results import SearchResult
from ml.retrieval.tune_hybrid import Replay, fusion_name, grid, run_fusions


def chunk(name: str) -> Chunk:
    return Chunk(
        chunk_id=f"{name}:en:docx:s1:c1", doc_id=name, language="en", chunk_index=1, title="t", section=None,
        page=None, unit_type="section", unit_id="s1", format="docx", source_path="x", doc_type="faq",
        category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text="text", word_count=1,
    )


class Fixed:
    def __init__(self, names):
        self.names, self.calls = names, 0

    def resolve_language(self, query, language="auto"):
        return "en" if language == "auto" else language

    def search(self, query, top_k=5, language="auto", filters=None):
        self.calls += 1
        return [SearchResult(rank=i, score=1.0, chunk=chunk(n)) for i, n in enumerate(self.names[:top_k], 1)]


QUESTIONS = [{"qid": "Q1_en", "language": "en", "question": "a", "relevant_doc_ids": ["x"]},
             {"qid": "Q2_en", "language": "en", "question": "b", "relevant_doc_ids": ["z"]}]


def test_replay_searches_once_and_serves_the_same_results():
    source = Fixed(["x", "y", "z"])
    replay = Replay(source, QUESTIONS)
    assert source.calls == 2  # one search per question, at the start
    first = replay.search("a", top_k=2, language="en")
    assert [r.chunk.doc_id for r in first] == ["x", "y"]
    replay.search("a", top_k=3, language="en")
    assert source.calls == 2  # nothing is searched again


def test_all_fusion_settings_are_evaluated_without_new_searches():
    dense, bm25 = Replay(Fixed(["x", "y"]), QUESTIONS), Replay(Fixed(["z", "x"]), QUESTIONS)
    evaluations = run_fusions(dense, bm25, QUESTIONS, grid())
    assert len(grid()) == 15 and len(evaluations) == 15
    assert fusion_name(2.0, 30) == "rrf dense*2 k=30"
    # a heavy dense weight reproduces the dense ranking: "x" first for both questions
    assert evaluations[fusion_name(4.0, 60)].scores[0]["hit@1"] == 1.0
