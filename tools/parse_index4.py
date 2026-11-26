#!/usr/bin/env python3
"""Разбор алфавитного указателя 4-го издания (text/izdanie_4/alfavitny_ukazatel.txt).

Указатель построен так: на каждую рубрику (произведение) приведены
параллельные ссылки на тома и страницы 4-го и 5-го изданий:

    А судьи кто? 5 (18) ноября
    1907 г.
    5 изд., 16, 159—166; 4 изд., 13, 134—140.

    Август Бебель. 8 (21) августа 1913 г.
    5 изд., 23, 363—369; 4 изд., 19, 263—268.

    В Бюро Центрального Исполнительного Комитета. 7(20) мая 1919 г.
    5 изд., 50, 5.

Правила:
  * первая ссылка рубрики — на 5-е издание, вторая — на 4-е;
  * рубрика только с одной ссылкой есть лишь в 5-м издании;
  * «*» в начале рубрики — документ опубликован впервые.

Цифры номера издания и слово «изд.» в OCR сильно искажены («а изд.»,
«иад.,», «S изд.»), поэтому маркер ссылки ищется небуквенно-цифровым
шаблоном, а номер издания восстанавливается по порядку ссылок.

Результат: compare/ukazatel4_entries.json
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
SRC = ROOT / "text" / "izdanie_4" / "alfavitny_ukazatel.txt"
OUT = ROOT / "compare"
OUT.mkdir(parents=True, exist_ok=True)

# маркер ссылки: «<номер> изд., <том>, <страницы>»; OCR-варианты слова «изд.»
MARKER_RE = re.compile(
    r"(?P<ed>[0-9а-яё]{1,2})\s*и[а-яё]{1,3}\s*[.,]{1,2}\s*(?P<vol>\d{1,2})\s*,\s*",
    re.IGNORECASE,
)

# дата в конце рубрики: «7(20) мая 1919 г.», «Раннее 25 (12) февраля 1905 г.»
DATE_TAIL_RE = re.compile(
    r"(?P<d>(?:Раннее|Позднее|Не позднее|Не ранее|Между|Во время|В день|До|После|"
    r"Январ[ья]|Феврал[ья]|Март[а]|Апрел[ья]|Ма[йя]|Июн[ья]|Июл[ья]|Август[а]|"
    r"Сентябр[ья]|Октябр[ья]|Ноябр[ья]|Декабр[ья]|"
    r"\d{1,2}\s*\(\s*\d{1,2}\s*\)|\d{1,2}\s+[а-яё]{3,})\s*"
    r"(?:\(?\s*\d{4}\s*\)?\s*г\.?)?\s*\.?\s*)$",
    re.IGNORECASE,
)


def clean(s: str) -> str:
    s = s.replace("­", "").replace("¬", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip(" ;,.•—-–— \n")


def parse(text: str) -> list[dict]:
    """Разбор указателя на рубрики произведений."""
    marks = list(MARKER_RE.finditer(text))
    if not marks:
        return []
    # блок ссылки: от маркера до «;» либо до следующего маркера
    blocks: list[tuple[int, int]] = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        semi = text.find(";", m.end(), end)
        if semi != -1:
            end = semi
        blocks.append((m.end(), end))

    out: list[dict] = []
    prev_end = 0
    for i, m in enumerate(marks):
        head = clean(text[prev_end:m.start()]).strip(" ;,.")
        prev_end = min(blocks[i][1] + 1, len(text))
        if not head:
            continue
        dm = DATE_TAIL_RE.search(head)
        title = clean(head[:dm.start()]) if dm else head
        date = clean(dm.group("d")) if dm else ""
        if not title:
            continue
        star = title[0] in "*·•●"
        if star:
            title = clean(title[1:])
        out.append({
            "title": title,
            "date": date,
            "new": star,
            "raw_header": head,
            "refs": [{
                "ed_raw": m.group("ed"),
                "volume": int(m.group("vol")),
                "pages": clean(text[blocks[i][0]:blocks[i][1]]),
            }],
        })
    return out


def main() -> int:
    if not SRC.exists():
        print(f"нет файла {SRC}")
        return 1
    text = SRC.read_text(encoding="utf-8", errors="replace")
    # основной алфавитный указатель — до предметного указателя к новым произведениям
    cut = text.rfind("ПРЕДМЕТНЫЙ УКАЗАТЕЛЬ К НОВЫМ ПРОИЗВЕДЕНИЯМ")
    if cut <= 0:
        cut = text.rfind("ПРЕДМЕТНЫЙ УКАЗАТЕЛЬ")
    body = text[:cut] if cut > 0 else text
    print(f"  всего символов: {len(text):,}; алфавитная часть: {len(body):,} "
          f"(предметный указатель отрезан на {cut})")

    entries = parse(body)
    print(f"  рубрик разобрано: {len(entries)}")

    for e in entries[:30]:
        print(f"   • {e['title'][:66]:68s} | {e['date'][:24]:26s} | "
              + "; ".join(f"{r['ed_raw']}:т{r['volume']} с.{r['pages']}" for r in e["refs"]))

    (OUT / "ukazatel4_entries.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  -> {OUT / 'ukazatel4_entries.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
