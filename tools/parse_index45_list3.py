#!/usr/bin/env python3
"""Разбор списка 3 справочного тома 4-го издания ПССЛ.

Список 3 — «СПИСОК РАБОТ И ДОКУМЕНТОВ В. И. ЛЕНИНА, РЕДАКЦИОННЫЕ ЗАГОЛОВКИ
И ДАТЫ НАПИСАНИЯ КОТОРЫХ УТОЧНЕНЫ В ПОЛНОМ СОБРАНИИ СОЧИНЕНИЙ (ПО СРАВНЕНИЮ
С 4 ИЗДАНИЕМ)».

Каждая запись построена по схеме:

    <заголовок и дата в ПССЛ>. см. <прежний заголовок и дата в 4-м издании>.

Вёрстка в две колонки, OCR их перемешивает, поэтому граница между
«прежним» и «новым» заголовком восстанавливается по указателю 5-го
издания: новый заголовок ищется среди заголовков index/works.json.

Результат: compare/index45_list3_retitled.tsv
"""
from __future__ import annotations

import csv
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
SRC = ROOT / "text" / "izdanie_4" / "alfavitny_ukazatel.txt"

H_L3 = "СПИСОК РАБОТ И ДОКУМЕНТОВ В. И. ЛЕНИНА,"
H_L4 = "СПИСОК ДОКУМЕНТОВ,"

SM_RE = re.compile(r"(?<![а-яё])см\.\s", re.IGNORECASE)


def find_line(lines: list[str], needle: str, start: int = 0) -> int:
    for i in range(start, len(lines)):
        if lines[i].startswith(needle):
            return i
    return -1


def norm(s: str) -> str:
    s = s.replace("­", "").replace("¬", " ")
    s = re.sub(r"-\s*\n\s*", "", s)
    s = re.sub(r"[ \t]+", " ", s)
    keep = [ln for ln in s.split("\n")
            if not re.fullmatch(r"[\s—–\-–—.…·]*", ln)]
    return "\n".join(keep)


class Titles:
    """Заголовки 5-го издания с обратным индексом по словам."""

    def __init__(self, path: Path):
        works = json.loads(path.read_text(encoding="utf-8"))
        self.items: list[dict] = []
        for w in works:
            t = w["title"].strip()
            if len(t) < 8:
                continue
            low = t.lower().replace("ё", "е")
            norm_s = re.sub(r"[^0-9a-zа-я]+", "", low)
            if len(norm_s) < 6:
                continue
            self.items.append({"title": t, "vol": w["volume"], "page": w.get("page", ""),
                               "norm": norm_s,
                               "words": set(re.findall(r"[0-9a-zа-я]{4,}", low))})
        self.inv: dict[str, list[int]] = {}
        for i, it in enumerate(self.items):
            for w in it["words"]:
                self.inv.setdefault(w, []).append(i)

    def best(self, text: str, cut: float = 0.80) -> tuple[dict | None, float]:
        low = text.lower().replace("ё", "е")
        n = re.sub(r"[^0-9a-zа-я]+", "", low)
        if len(n) < 8:
            return None, 0.0
        counts: dict[int, int] = {}
        for w in dict.fromkeys(re.findall(r"[0-9a-zа-я]{4,}", low)):
            bucket = self.inv.get(w)
            if not bucket or len(bucket) > 3000:
                continue
            for i in bucket:
                counts[i] = counts.get(i, 0) + 1
        best, best_r = None, 0.0
        for i in counts:
            it = self.items[i]
            r = SequenceMatcher(None, n, it["norm"]).ratio()
            if r > best_r:
                best_r, best = r, it
        if best is not None and best_r >= cut:
            return best, best_r
        return None, best_r


def split_point(chunk: str, titles: Titles) -> tuple[int, dict | None, float]:
    """Ищет границу между прежним и новым заголовком в куске текста."""
    cands = [m.end() for m in re.finditer(r"[.!?]\s+", chunk)]
    cands = [c for c in cands if 8 < c < len(chunk) - 8]
    best = None
    for p in cands[:14]:
        hit, r = titles.best(chunk[p:])
        if hit is not None and (best is None or r > best[2]):
            best = (p, hit, r)
        if r >= 0.95:
            break
    if best is None and cands:
        p = cands[0]
        hit, r = titles.best(chunk[p:], cut=0.55)
        best = (p, hit, r)
    if best is None:
        return -1, None, 0.0
    return best


def main() -> int:
    lines = SRC.read_text(encoding="utf-8", errors="replace").split("\n")
    i3 = find_line(lines, H_L3)
    i4 = find_line(lines, H_L4, i3)
    text = norm("\n".join(lines[i3:i4]))
    print(f"  список 3: строки {i3}—{i4}")

    titles = Titles(ROOT / "index" / "works.json")

    matches = list(SM_RE.finditer(text))
    print(f"  вхождений «см.»: {len(matches)}")
    chunks: list[str] = []
    prev = 0
    for m in matches:
        chunks.append(text[prev:m.start()])
        prev = m.end()
    chunks.append(text[prev:])

    rows: list[dict] = []
    new_title = chunks[0] if chunks else ""
    for k in range(1, len(chunks)):
        chunk = chunks[k]
        p, hit, score = split_point(chunk, titles)
        if p < 0:
            old = chunk
            nxt = ""
        else:
            old = chunk[:p]
            nxt = chunk[p:]
        rows.append({
            "new": re.sub(r"\s+", " ", new_title).strip(" .—–-"),
            "old": re.sub(r"\s+", " ", old).strip(" .—–-"),
            "next": re.sub(r"\s+", " ", nxt).strip(" .—–-"),
            "ed5_title": hit["title"] if hit else "",
            "tom": hit["vol"] if hit else "",
            "str": hit["page"] if hit else "",
            "score": round(score, 3),
        })
        new_title = nxt

    with (CMP / "index45_list3_retitled.tsv").open("w", encoding="utf-8") as fh:
        fh.write("заголовок_в_ПССЛ\tпрежний_заголовок_в_4_изд\t"
                 "сопоставлено_с_указателем_5_изд\tтом\tстр\tсходство\n")
        for r in rows:
            fh.write(f"{r['new']}\t{r['old']}\t{r['ed5_title']}\t{r['tom']}\t"
                     f"{r['str']}\t{r['score']}\n")

    matched = sum(1 for r in rows if r["ed5_title"])
    print(f"  записей: {len(rows)}, сопоставлено с указателем 5-го издания: {matched}")
    print(f"  -> {CMP / 'index45_list3_retitled.tsv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
