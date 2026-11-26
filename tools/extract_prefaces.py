#!/usr/bin/env python3
"""Извлечение редакторских предисловий к томам ранних изданий.

Предисловия — важный источник по истории изданий: в них редакция прямо
описывает, что добавлено, исключено или переработано по сравнению с
предыдущим изданием (например, предисловие к т. 20 2-го издания говорит,
что том «значительно пополнен по сравнению с 1 частью XX тома первого
издания» и включает свыше тридцати статей из «Правды» 1917 г., не вошедших
в 1-е издание).

Результат: compare/predisloviya/<издание>/<том>.txt + сводный markdown.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from edlib import find_headings  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
OUT = CMP / "predisloviya"

HEAD_WORDS = ("ОТ РЕДАКЦИИ", "ПРЕДИСЛОВИЕ", "ПРЕДИСЛОВIЕ", "ПРЕДИСЛОВIЯ",
              "ОТ РЕДАКТОРОВ", "РЕДАКЦИОННАЯ СТАТЬЯ", "ПРЕДИСЛОВIЕ К ТОМУ")

HEAD_RE = re.compile(r"^\s*(?:" + "|".join(re.escape(h) for h in HEAD_WORDS) +
                     r")\s*\.?\s*$", re.IGNORECASE)


def extract(text: str) -> tuple[str, int, int] | None:
    """Возвращает (текст предисловия, первая строка, последняя строка)."""
    lines = text.split("\n")
    start = -1
    for i, l in enumerate(lines):
        if HEAD_RE.match(l):
            start = i
            break
    if start < 0:
        return None
    # конец — следующий заголовок-произведение после предисловия
    heads = find_headings(text)
    end = len(lines)
    for h in heads:
        if h["line"] - 1 > start + 2:
            end = h["line"] - 1
            break
    body = "\n".join(lines[start:end]).strip()
    return body, start + 1, end


def main() -> int:
    for dirname, label in (("izdanie_2", "izdanie_2"), ("izdanie_4", "izdanie_4")):
        dest = OUT / dirname
        dest.mkdir(parents=True, exist_ok=True)
        for f in sorted((ROOT / "text" / dirname).glob("tom_*.txt")):
            text = f.read_text(encoding="utf-8", errors="replace")
            got = extract(text)
            if not got:
                print(f"  {dirname}/{f.name}: предисловие не найдено")
                continue
            body, a, b = got
            (dest / (f.stem + ".txt")).write_text(body, encoding="utf-8")
            print(f"  {dirname}/{f.name}: строки {a}—{b} ({len(body):,} симв.)")

    # сводка
    md = ["# Редакторские предисловия к томам ранних изданий\n"]
    for dirname, name in (("izdanie_2", "2-е издание (1925—1934)"),
                          ("izdanie_4", "4-е издание (1941—1967)")):
        files = sorted((OUT / dirname).glob("tom_*.txt"))
        if not files:
            continue
        md.append(f"\n## {name}\n")
        for f in files:
            body = f.read_text(encoding="utf-8").strip()
            md.append(f"\n### {f.stem}\n")
            md.append(body[:6000])
            md.append("")
    (CMP / "predisloviya.md").write_text("\n".join(md), encoding="utf-8")
    print(f"\n  -> {CMP / 'predisloviya.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
