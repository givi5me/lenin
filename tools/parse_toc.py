#!/usr/bin/env python3
"""Разбор оглавлений томов 1-го издания (text/izdanie_1/tom_*.txt).

В 1-м издании оглавление помещено в конце тома и оформлено так:

    Новые хозяйственные движения в крестьяйской жизни. По поводу
    книги В. Е. Постникова — «Южно-русское крестьянское хозяйство».
    9—60
    I ........................................ 13

Заголовок «СОДЕРЖАНИЕ» в OCR часто искажён («С О Д Е Р Ж А Н И Е .»),
поэтому ищется с допуском пробелов между буквами.

Результат: compare/toc_izdanie_1.json — по каждому тому список
{'title', 'page'}.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
CMP.mkdir(parents=True, exist_ok=True)

# «СОДЕРЖАНИЕ» / «ОГЛАВЛЕНИЕ» с любыми разрывами между буквами
TOC_HEAD = re.compile(
    r"^[СОДЕРЖАНИЕОГЛАВЛЕНИЕ\s.]{8,40}$", re.IGNORECASE)
# нормализованный вид: только буквы СОДЕРЖАНИЕ/ОГЛАВЛЕНИЕ
def _is_toc_head(line: str) -> bool:
    s = re.sub(r"[^А-Яа-яёЁ]", "", line)
    return s.upper() in ("СОДЕРЖАНИЕ", "ОГЛАВЛЕНИЕ")

PAGE_ONLY = re.compile(r"^[\s.·—\-–]*(\d{1,4})\s*(?:[—–-]\s*(\d{1,4}))?\s*[.,]?\s*$")
DOTS = re.compile(r"^(?P<title>.*?)\s*[.·]{4,}\s*(?P<page>\d{1,4})"
                  r"(?:\s*[—–-]\s*(?P<page2>\d{1,4}))?\s*[.,]?\s*$")
ROMAN_ONLY = re.compile(r"^[IVXLC]{1,6}\s*[.,]?\s*$", re.IGNORECASE)


def find_toc(lines: list[str]) -> int:
    """Индекс строки с заголовком оглавления (или -1)."""
    for i, l in enumerate(lines):
        if len(l.strip()) <= 40 and _is_toc_head(l):
            # оглавление в конце тома: ищем самое позднее вхождение,
            # если заголовок встречается один раз — берём его
            return i
    return -1


def parse_toc(lines: list[str], start: int, limit: int = 4000) -> list[dict]:
    entries: list[dict] = []
    buf: list[str] = []
    for i in range(start + 1, min(start + limit, len(lines))):
        raw = lines[i].strip()
        if not raw:
            if buf:
                continue
            continue
        # заголовок другого раздела — конец оглавления
        if _is_toc_head(raw) and len(raw) <= 40:
            break
        m = DOTS.match(raw)
        if m:
            title = re.sub(r"\s+", " ", m.group("title")).strip(" .—–-")
            if title:
                buf.append(title)
            page = m.group("page")
            page2 = m.group("page2")
            flush(buf, entries, page if not page2 else f"{page}—{page2}")
            buf = []
            continue
        m = PAGE_ONLY.match(raw)
        if m:
            p = m.group(1)
            p2 = m.group(2)
            flush(buf, entries, p if not p2 else f"{p}—{p2}")
            buf = []
            continue
        # обычная строка — часть названия
        if re.search(r"[А-Яа-яЁё]", raw):
            buf.append(raw)
        else:
            flush(buf, entries, "")
            buf = []
    flush(buf, entries, "")
    return entries


def flush(buf: list[str], entries: list[dict], page: str) -> None:
    if not buf:
        return
    title = re.sub(r"\s+", " ", " ".join(buf)).strip(" .—–-")
    title = title.replace("­", "")
    if not title or len(title) < 4:
        buf.clear()
        return
    if ROMAN_ONLY.match(title):
        buf.clear()
        return
    entries.append({"title": title, "page": page})
    buf.clear()


def main() -> int:
    out: dict[str, list[dict]] = {}
    for f in sorted((ROOT / "text" / "izdanie_1").glob("tom_*.txt")):
        lines = f.read_text(encoding="utf-8", errors="replace").split("\n")
        start = find_toc(lines)
        if start < 0:
            print(f"  {f.name}: оглавление не найдено")
            continue
        entries = parse_toc(lines, start)
        out[f.name] = entries
        print(f"  {f.name}: оглавление со строки {start + 1}, "
              f"позиций {len(entries)}")
        for e in entries[:8]:
            print(f"      с.{e['page']:>8s} | {e['title'][:70]}")
    (CMP / "toc_izdanie_1.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n  -> {CMP / 'toc_izdanie_1.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
