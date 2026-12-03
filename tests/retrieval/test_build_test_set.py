import csv

from ml.retrieval.evaluation.build_test_set import build_questions, parse_docs


def test_parse_docs_expands_ranges_and_ignores_dashes():
    assert parse_docs("CAT-01 \u00e0 CAT-03 | FAQ-05") == ["CAT-01", "CAT-02", "CAT-03", "FAQ-05"]
    assert parse_docs("PRO-01 | OPS-03 | FAQ-01") == ["PRO-01", "OPS-03", "FAQ-01"]
    assert parse_docs("\u2014") == []


def write_csv(path, header, rows, delimiter=","):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(header)
        writer.writerows(rows)


def test_build_questions_filters(tmp_path):
    intents = tmp_path / "intents.csv"
    write_csv(intents, ["intent_id", "docs_sources"], [
        ["order_tracking", "PRO-01 | OPS-03 | FAQ-01"],
        ["product_info", "CAT-01 \u00e0 CAT-02 | FAQ-06"],
        ["out_of_scope", "\u2014"],
    ])
    manual = tmp_path / "test_manual.csv"
    write_csv(manual, ["text", "intent", "lang"], [
        ["Where is my parcel?", "order_tracking", "en"],
        ["where is my parcel?", "order_tracking", "en"],              # duplicate
        ["Check the status of ORD482", "order_tracking", "en"],       # order id
        ["Fin wsl lcommande dyali", "order_tracking", "ma"],          # Darija
        ["Merci beaucoup", "out_of_scope", "fr"],                     # no documents
        ["Quel est le prix du laptop ?", "product_info", "fr"],
    ])
    questions, stats = build_questions(manual, intents)
    assert [q["qid"] for q in questions] == ["T001_en", "T002_fr"]
    assert questions[1]["relevant_doc_ids"] == ["CAT-01", "CAT-02", "FAQ-06"]
    assert questions[0]["intent"] == "order_tracking"
    assert stats["kept"] == 2 and stats["rows"] == 6
    assert stats["dropped: duplicate"] == 1
    assert stats["dropped: mentions an order id"] == 1
    assert stats["dropped: language ma"] == 1
