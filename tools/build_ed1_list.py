#!/usr/bin/env python3
"""Состав 1-го издания: список произведений с томами и страницами.

Источники:
  * систематический указатель 1924 г. (compare/index1_entries.json) —
    название, том, часть, страница;
  * сами тома 1-го издания (text/izdanie_1/tom_NN[_ch_N].txt) — по номеру
    страницы находим начало текста и снимаем заголовок как он напечатан.

Результат: compare/ed1_works.json — список
{'title', 'title_index', 'volume', 'part', 'page', 'file', 'line'}.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
BASE = ROOT / "text" / "izdanie_1"

PAGE_RE = re.compile(r"^\s*(\d{1,4})\s*$")
PART_RE = re.compile(r"^(?:i|1|ii|2|а|a|б|b|в|v|г|i{1,3})$", re.IGNORECASE)


def vol_files(volume: int) -> list[str]:
    """Файлы тома 1-го издания (том мог состоять из двух книг)."""
    out = []
    plain = BASE / f"tom_{volume:02d}.txt"
    if plain.exists():
        out.append(plain.name)
    else:
        for p in (1, 2, 3):
            f = BASE / f"tom_{volume:02d}_ch_{p}.txt"
            if f.exists():
                out.append(f.name)
    return out


def page_map(lines: list[str]) -> list[tuple[int, int]]:
    """Список (номер строки, номер страницы) по всем номерам страниц."""
    out = []
    for i, l in enumerate(lines):
        m = PAGE_RE.match(l)
        if m:
            out.append((i + 1, int(m.group(1))))
    return out


def heading_at(lines: list[str], start: int, limit: int = 25) -> tuple[str, int]:
    """Заголовок как напечатан: первые строки до начала прозы."""
    title_parts: list[str] = []
    end_line = start
    for i in range(start, min(start + limit, len(lines))):
        s = lines[i].strip()
        if not s:
            continue
        # номер страницы
        if PAGE_RE.match(s):
            continue
        letters = [c for c in s if c.isalpha()]
        if not letters:
            continue
        upper = sum(1 for c in letters if c.isupper()) / len(letters)
        if upper > 0.6:
            title_parts.append(s)
            end_line = i + 1
            continue
        if title_parts:
            break
        # строка со строчными — начало текста: заголовок не найден
        break
    return " ".join(title_parts).strip(), end_line


def main() -> int:
    entries = json.loads((CMP / "index1_entries.json").read_text(encoding="utf-8"))
    # убираем повторы (одно произведение указано в нескольких рубриках)
    seen: dict[tuple, dict] = {}
    for e in entries:
        key = (e["title"].lower().strip(), e["volume"], e["part"], e["page"])
        seen.setdefault(key, e)
    entries = list(seen.values())

    cache_lines: dict[str, list[str]] = {}
    cache_pages: dict[str, list[tuple[int, int]]] = {}

    def lines_of(fname: str) -> list[str]:
        if fname not in cache_lines:
            cache_lines[fname] = (BASE / fname).read_text(
                encoding="utf-8", errors="replace").split("\n")
            cache_pages[fname] = page_map(cache_lines[fname])
        return cache_lines[fname]

    out: list[dict] = []
    for e in entries:
        vol = e["volume"]
        if not vol:
            continue
        files = vol_files(vol)
        if not files:
            continue
        part = e["part"].lower()
        fname = files[0]
        if len(files) > 1:
            if part in ("1", "i", "а", "a"):
                fname = files[0]
            elif part in ("2", "ii", "б", "b", "в", "v"):
                fname = files[1] if len(files) > 1 else files[0]
            else:
                fname = files[0]
        lines = lines_of(fname)
        pages = cache_pages[fname]
        target = int(e["page"]) if str(e["page"]).isdigit() else None
        if target is None:
            continue
        # строка, где начинается нужная страница
        best_line = None
        for ln, num in pages:
            if num == target:
                best_line = ln
                break
        if best_line is None:
            continue
        # заголовок может стоять на 2-4 строки выше (заголовок + подзаголовок)
        title, hline = heading_at(lines, max(0, best_line - 6))
        out.append({
            "title": title or e["title"],
            "title_index": e["title"],
            "volume": vol, "part": e["part"], "page": e["page"],
            "file": fname, "line": best_line, "heading_line": hline,
        })

    (CMP / "ed1_works.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  записей: {len(out)}")
    for r in out[:15]:
        print(f"   т.{r['volume']} с.{r['page']:>4s} {r['file']}:{r['line']:<6} "
              f"| {r['title'][:70]}")
    print(f"\n  -> {CMP / 'ed1_works.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
