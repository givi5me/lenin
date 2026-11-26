#!/usr/bin/env python3
"""Разбор алфавитного указателя 4-го издания (справочный том).

Указатель 4-го издания печатает для каждого произведения ссылки сразу на
оба издания:

    Государство и революция. Учение марксизма о государстве
    и задачи пролетариата в революции. Август—сентябрь 1917 г.;
    ранее 17 декабря 1918 г.
    5 изд., 33, 1—120; 4 изд., 25, 353—462.

Это готовая редакционная таблица соответствия томов и страниц 4-го и
5-го изданий — самый надёжный источник для сравнения состава.

OCR-текст сильно искажён, поэтому разбор идёт по всему тексту сразу:
границы записей — позиции ссылок «N изд., том, страницы».

Результаты:
  compare/index45_works.json  — произведения с томами/страницами обоих изданий
  compare/index45_only5.tsv    — есть только в 5-м издании
  compare/index45_only4.tsv    — есть только в 4-м издании
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
SRC = ROOT / "text" / "izdanie_4" / "alfavitny_ukazatel.txt"

# «изд» в OCR: изд, иад, илд, изл, иа.
EDW = r"(?:изд|иад|и[зс]л|иа[д.]|изл)"
# «5 изд.» — OCR часто даёт «б изд.»
ED_FIX = {"б": "5", "Б": "5", "з": "3", "З": "3", "а": "4", "А": "4", "ч": "4"}
ED_CHARS = "".join(sorted(set("0123456789" + "".join(ED_FIX.keys()))))

REF_RE = re.compile(
    rf"(?P<ed>[{ED_CHARS}])\s*{EDW}\.?\s*[,;]?\s*"
    rf"(?P<vol>\d{{1,2}})\s*[,;]\s*"
    rf"(?P<p1>\d{{1,4}})\s*(?:[—–\-]\s*(?P<p2>\d{{1,4}}))?",
    re.IGNORECASE)
ONLY_RE = re.compile(rf"только\s+в\s+([{ED_CHARS}])\s*{EDW}", re.IGNORECASE)
# служебные строки, которые не являются частью названия
FILLER_RE = re.compile(r"^[\s—–\-–—.…·]*$")


def normalize_ocr(text: str) -> str:
    """Мелкие правки типичных ошибок OCR."""
    text = text.replace("­", "")
    text = re.sub(r"-\s*\n\s*", "", text)       # переносы
    text = re.sub(r"\n{2,}", "\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text


def fix_ed(ch: str) -> str:
    return ED_FIX.get(ch, ch)


def main() -> int:
    raw = SRC.read_text(encoding="utf-8", errors="replace")
    text = normalize_ocr(raw)

    # начало алфавитного указателя
    m = re.search(r"АЛФАВИТНЫЙ\s+УКАЗАТЕЛЬ\s+ПРОИЗВЕДЕНИЙ", text, re.IGNORECASE)
    start = m.end() if m else 0

    refs: list[tuple[int, int, int, int, int]] = []   # pos, ed, vol, p1, p2
    for mm in REF_RE.finditer(text, start):
        ed = fix_ed(mm.group("ed"))
        if ed not in ("4", "5"):
            continue
        vol = int(mm.group("vol"))
        p1 = int(mm.group("p1"))
        p2 = int(mm.group("p2")) if mm.group("p2") else p1
        refs.append((mm.start(), mm.end(), int(ed), vol, p1 * 100000 + p2))

    # «только в N изд.» — запись без обычных ссылок
    onlys = [(mm.start(), mm.end(), int(fix_ed(mm.group(1))))
             for mm in ONLY_RE.finditer(text, start)]

    events: list[tuple[int, int, str, dict]] = []
    for pos, end, ed, vol, packed in refs:
        events.append((pos, end, "ref", {"ed": ed, "vol": vol,
                                        "p1": packed // 100000,
                                        "p2": packed % 100000}))
    for pos, end, ed in onlys:
        events.append((pos, end, "only", {"ed": ed}))
    events.sort()

    # заголовок записи — текст между предыдущей ссылкой и текущей;
    # если между ссылками ничего нет (продолжение «5 изд., 33, 1—120; 4 изд., …»),
    # текущая ссылка относится к той же записи
    entries: list[dict] = []
    prev_end = start
    cur: dict | None = None

    def is_tail(seg: str) -> bool:
        s = seg.strip()
        return len(s) < 3 or re.fullmatch(r"[\s\d,;.…—–\-]*", s) is not None

    for pos, end, kind, data in events:
        seg = text[prev_end:pos]
        title = re.sub(r"\s+", " ", seg).strip(" .—–-\n")
        if cur is not None and is_tail(seg):
            # продолжение той же записи — добавляем ссылку
            if kind == "ref":
                cur.setdefault("refs", []).append(data)
            else:
                cur["only"] = data["ed"]
            prev_end = end
            continue
        if cur is not None:
            entries.append(cur)
        if kind == "ref":
            cur = {"title": title, "refs": [data]}
        else:
            cur = {"title": title, "refs": [], "only": data["ed"]}
        prev_end = end
    if cur is not None:
        entries.append(cur)

    # объединение: запись без ссылки «только в N изд.» + следующая запись
    merged: list[dict] = []
    for e in entries:
        if e.get("only") and not e["refs"] and merged:
            merged[-1]["only"] = e["only"]
            merged[-1]["title"] = (merged[-1]["title"] + " " + e["title"]).strip()
            continue
        merged.append(e)

    out: list[dict] = []
    for e in merged:
        if not e.get("title"):
            continue
        t = e["title"]
        short = re.split(r"(?<=[.!?])\s", t)[0][:200]
        v5 = next((r for r in e["refs"] if r["ed"] == 5), None)
        v4 = next((r for r in e["refs"] if r["ed"] == 4), None)
        out.append({
            "title": t,
            "short": short,
            "vol5": v5["vol"] if v5 else "",
            "p5": f"{v5['p1']}—{v5['p2']}" if v5 else "",
            "vol4": v4["vol"] if v4 else "",
            "p4": f"{v4['p1']}—{v4['p2']}" if v4 else "",
            "only": e.get("only", ""),
        })

    (CMP / "index45_works.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # разбиение на группы: записи с ссылкой на 5-е и/или 4-е издание
    both = [e for e in out if e["vol5"] and e["vol4"]]
    only5 = [e for e in out if e["vol5"] and not e["vol4"]]
    only4 = [e for e in out if e["vol4"] and not e["vol5"]]
    flag5 = [e for e in out if e.get("only") == 5]
    flag4 = [e for e in out if e.get("only") == 4]

    def dump(rows: list[dict], path: Path) -> None:
        lines = ["изд4_том\tизд4_стр\tизд5_том\tизд5_стр\tназвание"]
        for e in rows:
            lines.append(f"{e['vol4'] or '-'}\t{e['p4'] or '-'}\t"
                         f"{e['vol5'] or '-'}\t{e['p5'] or '-'}\t{e['title']}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    dump(only5, CMP / "index45_only5.tsv")
    dump(only4, CMP / "index45_only4.tsv")

    print(f"  всего записей: {len(out)}")
    print(f"  ссылка на оба издания: {len(both)}")
    print(f"  только 5-е (по ссылке): {len(only5)}")
    print(f"  только 4-е (по ссылке): {len(only4)}")
    print(f"  помечено «только в 5 изд.»: {len(flag5)}")
    print(f"  помечено «только в 4 изд.»: {len(flag4)}")
    for e in only4[:10]:
        print(f"   только в 4-м: т.{e['vol4']} с.{e['p4']} | {e['title'][:70]}")
    print(f"  -> {CMP / 'index45_works.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
