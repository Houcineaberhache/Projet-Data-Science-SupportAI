"""Print a compact outline of the corpus: one line per document.

    python -m ml.retrieval.inspect_corpus --language en
"""
from __future__ import annotations

import argparse
import sys

from .data_loader import load_chunks


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--language", default="en", choices=["en", "fr"])
    parser.add_argument("--max-chars", type=int, default=800)
    args = parser.parse_args()

    chunks, _ = load_chunks(strict=False)
    docs: dict[str, list] = {}
    for chunk in chunks:
        if chunk.language == args.language:
            docs.setdefault(chunk.doc_id, []).append(chunk)

    for doc_id in sorted(docs):
        items = docs[doc_id]
        first = items[0]
        labels = []
        for c in items:
            label = c.section or " ".join(c.text.split())[:100]
            labels.append(label)
        line = " ; ".join(labels)
        if len(line) > args.max_chars:
            line = line[: args.max_chars] + "..."
        print(f"{doc_id} | {first.title} [{first.doc_type}, {len(items)} chunks]")
        print(f"    {line}")


if __name__ == "__main__":
    main()
