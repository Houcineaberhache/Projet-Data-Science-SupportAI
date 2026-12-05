"""Build retrieval question sets from the NLP team's labelled questions.

    python -m ml.retrieval.evaluation.build_test_set                 # the TEST set (manual questions)
    python -m ml.retrieval.evaluation.build_test_set --source ml/nlp/data/train.csv \\
        --out ml/retrieval/evaluation/tuning_set.jsonl --prefix U \\
        --exclude ml/retrieval/evaluation/test_set.jsonl --max-per-intent 40   # a TUNING set

The questions come from ml/nlp/data/test_manual.csv (written by someone else, not
used to choose or tune anything here). The relevant documents of a question are
the `docs_sources` of its intent in data/annotations/intents.csv (Data Engineering).

Dropped on purpose: other languages than English and French, questions without a
documentary answer (out_of_scope), questions about a specific order (they are
answered by the backend API, not by retrieval), and duplicates.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from ..config import ROOT

INTENTS_CSV = ROOT / "data" / "annotations" / "intents.csv"
MANUAL_CSV = ROOT / "ml" / "nlp" / "data" / "test_manual.csv"
OUT = ROOT / "ml" / "retrieval" / "evaluation" / "test_set.jsonl"

DOC_RE = re.compile(r"^[A-Z]{2,4}-\d{2}$")
RANGE_RE = re.compile(r"^([A-Z]{2,4})-(\d+)\s+\S+\s+([A-Z]{2,4})-(\d+)$")  # "CAT-01 à CAT-06"
ORDER_ID_RE = re.compile(r"\bORD\d+\b", re.IGNORECASE)


def parse_docs(cell: str) -> list[str]:
    """'CAT-01 à CAT-03 | FAQ-05' -> ['CAT-01', 'CAT-02', 'CAT-03', 'FAQ-05']."""
    docs: list[str] = []
    for part in cell.split("|"):
        part = part.strip()
        match = RANGE_RE.match(part)
        if match and match.group(1) == match.group(3):
            prefix = match.group(1)
            docs += [f"{prefix}-{n:02d}" for n in range(int(match.group(2)), int(match.group(4)) + 1)]
        elif DOC_RE.match(part):
            docs.append(part)
    return docs


def load_intent_docs(path: Path = INTENTS_CSV) -> dict[str, list[str]]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {row["intent_id"]: parse_docs(row["docs_sources"]) for row in csv.DictReader(f)}


def build_questions(
    manual_path: Path = MANUAL_CSV,
    intents_path: Path = INTENTS_CSV,
    languages: tuple[str, ...] = ("en", "fr"),
    drop_order_ids: bool = True,
    prefix: str = "T",
    exclude: set[tuple[str, str]] | None = None,
    max_per_intent: int | None = None,
    seed: int = 0,
) -> tuple[list[dict[str, Any]], Counter]:
    intent_docs = load_intent_docs(intents_path)
    stats: Counter = Counter()
    questions: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    with open(manual_path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = {"text", "intent", "lang"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{manual_path} has no column {sorted(missing)}; columns are {reader.fieldnames}")
        for row in reader:
            stats["rows"] += 1
            text, intent, lang = row["text"].strip(), row["intent"].strip(), row["lang"].strip()
            if lang not in languages:
                stats[f"dropped: language {lang}"] += 1
            elif not intent_docs.get(intent):
                stats[f"dropped: no documents for intent {intent}"] += 1
            elif drop_order_ids and ORDER_ID_RE.search(text):
                stats["dropped: mentions an order id"] += 1
            elif (text.casefold(), lang) in seen:
                stats["dropped: duplicate"] += 1
            elif exclude and (text.casefold(), lang) in exclude:
                stats["dropped: also in the excluded set"] += 1
            else:
                seen.add((text.casefold(), lang))
                questions.append({
                    "language": lang,
                    "question": text,
                    "relevant_doc_ids": intent_docs[intent],
                    "intent": intent,
                })

    if max_per_intent:  # a balanced, reproducible sample
        order = list(range(len(questions)))
        random.Random(seed).shuffle(order)
        taken: Counter = Counter()
        keep = set()
        for i in order:
            if taken[questions[i]["intent"]] < max_per_intent:
                taken[questions[i]["intent"]] += 1
                keep.add(i)
        stats["dropped: over the per-intent limit"] = len(questions) - len(keep)
        questions = [q for i, q in enumerate(questions) if i in keep]

    for n, q in enumerate(questions, start=1):
        q["qid"] = f"{prefix}{n:03d}_{q['language']}"
    stats["kept"] = len(questions)
    return questions, stats


def load_excluded(path: Path) -> set[tuple[str, str]]:
    with open(path, encoding="utf-8") as f:
        items = [json.loads(line) for line in f if line.strip()]
    return {(item["question"].strip().casefold(), item["language"]) for item in items}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=MANUAL_CSV, help="CSV with text, intent, lang")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--prefix", default="T", help="question id prefix (T = test, U = tuning)")
    parser.add_argument("--exclude", type=Path, help="JSONL question set whose questions must not appear")
    parser.add_argument("--max-per-intent", type=int)
    parser.add_argument("--keep-order-ids", action="store_true")
    args = parser.parse_args()

    questions, stats = build_questions(
        args.source, drop_order_ids=not args.keep_order_ids, prefix=args.prefix,
        exclude=load_excluded(args.exclude) if args.exclude else None,
        max_per_intent=args.max_per_intent)
    args.out.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in questions) + "\n",
                        encoding="utf-8")
    for key, value in stats.items():
        print(f"{key:55} {value}")
    print("\nper language:", dict(Counter(q["language"] for q in questions)))
    per_intent = Counter(q["intent"] for q in questions)
    docs_per_intent = {q["intent"]: len(q["relevant_doc_ids"]) for q in questions}
    print("per intent (questions / acceptable documents):")
    for intent, n in sorted(per_intent.items()):
        print(f"  {intent:22} {n:4} / {docs_per_intent[intent]}")
    print(f"\nsaved: {args.out}")


if __name__ == "__main__":
    main()
