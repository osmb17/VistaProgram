from __future__ import annotations

import argparse
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.retrieval_memory import (
    build_structure_archetype_corpus,
    write_structure_archetype_corpus,
)


def main() -> None:
    ap = argparse.ArgumentParser(description="Build structure-archetype retrieval corpus from reviewed overrides and gold CSV cases.")
    ap.add_argument("--db", default="", help="Path to cnstruct SQLite DB (optional)")
    ap.add_argument("--gold-dir", default="", help="Path to gold examples root (optional)")
    ap.add_argument("--out", default="out/retrieval/structure_archetype_corpus.jsonl", help="Output corpus JSONL path")
    args = ap.parse_args()

    db_path = Path(args.db) if str(args.db).strip() else None
    gold_dir = Path(args.gold_dir) if str(args.gold_dir).strip() else None
    out_path = Path(args.out)

    entries = build_structure_archetype_corpus(db_path=db_path, gold_dir=gold_dir)
    write_structure_archetype_corpus(entries, out_path)

    print(f"Wrote {len(entries)} retrieval entries to {out_path}")


if __name__ == "__main__":
    main()
