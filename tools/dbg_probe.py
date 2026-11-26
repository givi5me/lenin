#!/usr/bin/env python3
"""Диагностика выбора «домашнего» тома раннего издания.

Показывает, сколько зондов каждого произведения нашлось в каждом томе
раннего издания — так видно, выбирается ли правильный том.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from diff_work import Edition5, EarlyEdition, make_anchors, NPROBE  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")


def main() -> int:
    edition = sys.argv[1] if len(sys.argv) > 1 else "4"
    works_file = Path(sys.argv[2]) if len(sys.argv) > 2 else \
        ROOT / "compare" / "batch_works.txt"
    queries = [q.strip() for q in
               works_file.read_text(encoding="utf-8").split("\n") if q.strip()]
    ed5 = Edition5()
    ed = EarlyEdition(edition)
    prepared = []
    for q in queries:
        cands = ed5.find(q)
        if not cands:
            print(f"== {q}: в 5-м издании не найдено")
            continue
        work = cands[0]
        start, end = ed5.body_range(work)
        v5 = ed5.volume(work["volume"])
        body = [v5.words[i] for i, ln in enumerate(v5.word_line) if start <= ln <= end]
        anchors = make_anchors(body)
        prepared.append((q, anchors))
        print(f"== {q} (5-е: т.{work['volume']}, {len(body)} слов, "
              f"{len(anchors)} якорей)")
    hits = ed.probe_pass(prepared, nprobe=NPROBE)
    for q, _ in prepared:
        found = hits.get(q, {})
        top = sorted(found.items(), key=lambda kv: -len(kv[1]))[:4]
        home = ed.home_volume(found) if found else None
        print(f"   -> {home}: " +
              ", ".join(f"{f}:{len(v)}" for f, v in top))
    return 0


if __name__ == "__main__":
    sys.exit(main())
