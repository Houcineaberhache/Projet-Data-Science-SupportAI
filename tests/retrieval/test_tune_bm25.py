from ml.retrieval.models import Chunk
from ml.retrieval.tune_bm25 import DEFAULT, grid, name_of, run_grid


def chunk(doc_id: str, text: str) -> Chunk:
    return Chunk(
        chunk_id=f"{doc_id}:en:docx:s1:c1", doc_id=doc_id, language="en", chunk_index=1, title=f"Title {doc_id}",
        section=None, page=None, unit_type="section", unit_id="s1", format="docx", source_path="x",
        doc_type="faq", category="c", chunking_profile="p", version="1.0", effective_date="2026-09-01",
        text=text, word_count=len(text.split()),
    )


CHUNKS = [chunk(f"D{i}", f"unique{i} words about topic{i} and subject{i}") for i in range(8)]
QUESTIONS = [{"qid": f"Q{i}_en", "language": "en", "question": f"topic{i} subject{i}",
              "relevant_doc_ids": [f"D{i}"]} for i in range(4)]


def test_grid_contains_the_default_and_every_combination():
    configs = grid()
    assert len(configs) == 4 * 3 * 2 * 2
    assert DEFAULT in configs
    assert len({name_of(c) for c in configs}) == len(configs)


def test_run_grid_evaluates_every_configuration():
    configs = [DEFAULT, {**DEFAULT, "k1": 0.9, "stem": False}]
    evaluations = run_grid(CHUNKS, QUESTIONS, configs)
    assert set(evaluations) == {name_of(c) for c in configs}
    assert all(len(e.scores) == len(QUESTIONS) for e in evaluations.values())
    assert evaluations[name_of(DEFAULT)].scores[0]["hit@1"] == 1.0
