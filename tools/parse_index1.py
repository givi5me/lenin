#!/usr/bin/env python3
"""Разбор систематического указателя к 1-му изданию (1924).

Указатель (В. Быстрянский, «Систематический указатель к сочинениям
В. И. Ленина», 2-е доп. изд., 1924) перечисляет все произведения первого
издания с указанием тома и страниц:

    Аграрный вопрос.                          <- рубрика
    Рецензия на книгу К. Каутского ... (I, 433 сл.).
    Резолюция о земельном вопросе апрельской конференции 1917 года
    (XIV х, 124 сл.).                          <- название в две строки

Ссылки в оригинале иногда разорваны на две строки, иногда содержат
несколько ссылок — поэтому строки сначала собираются в «логические»
(пока скобки не сбалансированы).

Результат: compare/index1_entries.json — список
{'title', 'volume', 'part', 'page', 'line'}.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
SRC = (ROOT / "text" / "izdanie_1" /
       "ukazatel_систематический_указатель_к_сочинениям_в_и_ленина_1924г.txt")

PAGE_RE = re.compile(r"(?<!\d)(\d{1,4})\s*(?:сл|след|—|–|-)?")
RUBRIC_RE = re.compile(r"^[А-ЯЁ][^.]{2,70}\.\s*$")

ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7,
         "VIII": 8, "IX": 9, "X": 10, "XI": 11, "XII": 12, "XIII": 13,
         "XIV": 14, "XV": 15, "XVI": 16, "XVII": 17, "XVIII": 18,
         "XIX": 19, "XX": 20}


def split_ref(buf: str) -> tuple[str, str] | None:
    """Делит запись на название и ссылку (текст в скобках в конце)."""
    s = buf.rstrip()
    if not s.endswith((")", ").")):
        return None
    # ищем открывающую скобку, соответствующую последней закрывающей
    depth = 0
    start = -1
    for i in range(len(s) - 1, -1, -1):
        if s[i] == ")":
            depth += 1
        elif s[i] == "(":
            depth -= 1
            if depth == 0:
                start = i
                break
    if start < 0:
        return None
    title = s[:start].strip()
    ref = s[start + 1:-1].strip()
    ref = re.sub(r"[\s.]+$", "", ref)
    return title, ref


def parse_ref(ref: str) -> tuple[int | None, str, str]:
    """Возвращает (номер тома, часть, страницы).

    Ссылка в оригинале: «(XIV х, 124 сл.)» — том, часть, страницы.
    OCR часто разбивает римские цифры пробелами («X I 1 , 147»), поэтому
    ссылка сначала «схлопывается» без пробелов. Берётся первая ссылка
    из возможного перечня.
    """
    first = ref.split(";")[0]
    s = first.replace("И", "II").replace("і", "I").replace("І", "I")
    s = re.sub(r"\s+", "", s)
    vol = None
    part = ""
    pages = ""
    m = re.match(r"^([IVXLC]{1,7})", s)
    if m:
        vol = ROMAN.get(m.group(1))
        rest = s[m.end():]
        pm = re.match(r"^([IVXLC]{1,3}|\d{1,2})(?=[,;.])", rest)
        if pm:
            part = pm.group(1)
            rest = rest[pm.end():]
        pg = PAGE_RE.search(rest)
        pages = pg.group(1) if pg else ""
    else:
        pg = PAGE_RE.search(s)
        pages = pg.group(1) if pg else ""
    return vol, part, pages


def main() -> int:
    raw_lines = SRC.read_text(encoding="utf-8", errors="replace").split("\n")
    lines: list[tuple[int, str]] = []
    for i, raw in enumerate(raw_lines):
        s = raw.replace("\x0c", " ").strip()
        if not s:
            continue
        up = s.upper()
        if up.startswith(("СИСТЕМАТИЧЕСКИЙ", "УКАЗАТЕЛЬ", "СОЧИНЕНИЯ",
                          "РАБОЧЕЕ ИЗДАТЕЛЬСТВО", "ЛЕНИНГРАД", "ПРЕДИСЛОВИЕ",
                          "ГОСУДАРСТВЕННОЕ", "ИЗДАТЕЛЬСТВО", "М О С К В А",
                          "В. БЫСТРЯНСКИЙ", "К СОЧИНЕНИЯМ")):
            continue
        lines.append((i + 1, s))

    entries: list[dict] = []
    rubrics: list[dict] = []

    def record(title: str, ref: str, line_no: int) -> None:
        vol, part, page = parse_ref(ref)
        title = re.sub(r"\s+", " ", title.replace("­", "")).strip(" .,")
        # слишком длинный «заголовок» — это проза (вступление, примечание)
        if 4 <= len(title) and len(title.split()) <= 14:
            entries.append({"title": title, "volume": vol, "part": part,
                            "page": page, "line": line_no})

    k = 0
    n = len(lines)
    while k < n:
        line_no, s = lines[k]
        # 1) ссылка разорвана на несколько строк — дописываем следующие
        if s.count("(") > s.count(")"):
            j = k + 1
            while j < n and s.count("(") > s.count(")"):
                s = s + " " + lines[j][1]
                j += 1
            sp = split_ref(s)
            if sp:
                record(sp[0], sp[1], line_no)
            k = j
            continue
        # 2) название на одной строке, ссылка — на следующей
        if not s.endswith((")", ").")) and k + 1 < n and lines[k + 1][1].startswith("("):
            sp = split_ref(s + " " + lines[k + 1][1])
            if sp:
                record(sp[0], sp[1], line_no)
            k += 2
            continue
        # 3) обычная запись
        if s.endswith((")", ").")):
            sp = split_ref(s)
            if sp:
                record(sp[0], sp[1], line_no)
            k += 1
            continue
        # 4) рубрика или проза
        if RUBRIC_RE.match(s) and len(s) < 75:
            rubrics.append({"rubric": s.rstrip("."), "line": line_no})
        k += 1

    (CMP / "index1_entries.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    (CMP / "index1_rubrics.json").write_text(
        json.dumps(rubrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  произведений: {len(entries)}")
    print(f"  рубрик: {len(rubrics)}")
    from collections import Counter
    c = Counter(e["volume"] for e in entries)
    print("  по томам:", dict(sorted(c.items(), key=lambda kv: (kv[0] is None, kv[0]))))
    for e in entries[:8]:
        print(f"     т.{e['volume']} {e['part']} с.{e['page']} | {e['title'][:70]}")
    print(f"\n  -> {CMP / 'index1_entries.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
