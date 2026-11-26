#!/usr/bin/env python3
"""Сводка по посекционным сопоставлениям текстов между изданиями.

Читает JSON-файлы из compare/diff_text/ и собирает сводную таблицу
(покрытие якорей, среднее сходство, отношение объёмов) — так, чтобы
сводку можно было пересобрать после частичных прогонов, не смешивая
старую и новую выдачу.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

CMP = Path("/home/vasiliadi/Lenin/compare")
OUT = CMP / "diff_text"


def main() -> int:
    files = sorted(p for p in OUT.glob("*.json") if not p.name.startswith("_"))
    if not files:
        print("нет файлов сопоставления")
        return 1
    rows = []
    for p in files:
        d = json.loads(p.read_text(encoding="utf-8"))
        work = d.get("work", {})
        title = work.get("title", p.stem)
        vol = work.get("volume", "?")
        for r in d.get("results", []):
            rows.append({
                "title": title, "volume": vol, "edition": r.get("edition", "?"),
                "coverage": r.get("coverage", 0), "sim": r.get("avg_similarity", 0),
                "ratio": r.get("words_ratio", 0), "home": r.get("home_volume", "?"),
                "found": r.get("anchors_found", 0), "total": r.get("anchors_total", 0),
                "file": p.name,
            })
    rows.sort(key=lambda r: (r["title"], r["edition"]))
    md = ["# Сводка посекционного сопоставления текстов\n",
          "Сравнение 5-го издания ПССЛ со 2-м и 4-м изданиями: якоря — фрагменты",
          "по 8 слов через каждые ~200 слов; сходство — пословное выравнивание",
          "между соседними найденными якорями.\n",
          "| Произведение | Том 5-го | Издание | Том раннего изд. | Якорей | "
          "Покрытие | Сходство | Объём |",
          "|---|---:|---|---|---:|---:|---:|---:|"]
    for r in rows:
        md.append(f"| {r['title'][:58]} | {r['volume']} | {r['edition']}-е | "
                  f"{r['home']} | {r['found']}/{r['total']} | "
                  f"{r['coverage']:.0%} | {r['sim']:.3f} | {r['ratio']:.0%} |")
    # средние по изданиям
    for ed in sorted({r["edition"] for r in rows}):
        sub = [r for r in rows if r["edition"] == ed]
        cov = sum(r["coverage"] for r in sub) / len(sub)
        sim = sum(r["sim"] for r in sub) / len(sub)
        rat = sum(r["ratio"] for r in sub) / len(sub)
        md.append(f"\nСредние по {ed}-му изданию ({len(sub)} произведений): "
                  f"покрытие {cov:.0%}, сходство {sim:.3f}, объём {rat:.0%}.")
    (OUT / "_svodka.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"строк: {len(rows)} -> {OUT / '_svodka.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
