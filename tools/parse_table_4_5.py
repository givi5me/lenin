#!/usr/bin/env python3
"""Разбор «ТАБЛИЦЫ СООТВЕТСТВИЯ ТОМОВ И СТРАНИЦ 4 И 5 ИЗДАНИЙ».

Источник: справочный том 4-го издания ПССЛ (PDF с OCR-слоем), печатные
страницы 619—752.  Таблица набрана в шесть колонок (три пары
«4 издание | 5 издание»), поэтому обычное чтение текста перемешивает
колонки.  Здесь используются координаты слов (pdftotext -bbox-layout):
положение колонок берётся из заголовка каждой страницы («том», «стр.»),
слова раскладываются по полосам и строкам, ячейки склеиваются, строки
сопоставляются попарно по вертикали.

Результат: compare/tablica_4_5.tsv — построчная перекрёстная ссылка.
"""
from __future__ import annotations

import re
import statistics
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"

ROW_TOL = 3.0         # допуск по вертикали при группировке слов в строку
Y_HEAD = (28.0, 58.0)  # полоса заголовка таблицы
Y_MIN = 58.0          # ниже заголовка начинаются данные
DASHES = {"—", "–", "-", "―", "‑"}
STR_RE = re.compile(r"(стр|СЦ|СГ|CT)", re.IGNORECASE)
TABLE_HEAD_RE = re.compile(r"ТАБЛИЦ|СООТВЕТ|ТОМОВ|СТРАНИЦ|ИЗДАН", re.IGNORECASE)
VOL_OCR_TRANS = str.maketrans({
    "S": "3", "З": "3", "з": "3",
    "O": "0", "О": "0", "о": "0",
    "I": "1", "l": "1", "|": "1", "!": "1",
    "Б": "6", "б": "6",
    "B": "8", "В": "8",
})


def parse_vol_num(tok: str) -> int | None:
    """Распознаёт номер тома (1..55) с поправкой на типичные сбои OCR."""
    raw = tok.strip(".,;:\\/")
    if not raw or raw in {"|", "!", "I", "l", "!|"}:
        return None
    s = raw.translate(VOL_OCR_TRANS)
    if not s.isdigit():
        return None
    v = int(s)
    return v if 1 <= v <= 55 else None


def words_of(page) -> list[tuple[float, float, float, str]]:
    out = []
    for w in page.iter():
        if not w.tag.endswith("word"):
            continue
        x0 = float(w.get("xMin")); x1 = float(w.get("xMax"))
        y0 = float(w.get("yMin")); y1 = float(w.get("yMax"))
        txt = (w.text or "").strip()
        if not txt:
            continue
        out.append((x0, x1, (y0 + y1) / 2, txt))
    return out


def header_anchors(words) -> list[float]:
    """Положение шести колонок по словам «стр.» в заголовке."""
    xs = []
    for x0, x1, yc, txt in words:
        if not (Y_HEAD[0] <= yc <= Y_HEAD[1]):
            continue
        if STR_RE.search(txt) and len(txt) <= 8:
            xs.append(x0)
    xs.sort()
    out = []
    for x in xs:
        if not out or x - out[-1] > 12:
            out.append(x)
    return out if len(out) == 6 else []


def cluster_rows(words: list) -> list[dict]:
    words = sorted(words, key=lambda t: (t[2], t[0]))
    rows: list[dict] = []
    for w in words:
        if rows and abs(rows[-1]["y"] - w[2]) <= ROW_TOL:
            r = rows[-1]
            r["y"] = (r["y"] * len(r["items"]) + w[2]) / (len(r["items"]) + 1)
            r["items"].append(w)
        else:
            rows.append({"y": w[2], "items": [w]})
    return rows


def cell_of(items: list[tuple[float, float, str]]) -> str:
    """Текст ячейки из токенов, расположенных по горизонтали."""
    if not items:
        return ""
    items = sorted(items, key=lambda t: t[0])
    keep = []
    for x0, x1, txt in items:
        if txt in DASHES and any(
                x0 < o0 and o1 < x1 for o0, o1, ot in items if ot != txt):
            continue
        keep.append((x0, x1, txt))
    out = []
    for i, (_, _, txt) in enumerate(keep):
        if txt in DASHES:
            if out and i + 1 < len(keep):
                out.append("—")
            continue
        out.append(txt)
    s = " ".join(out)
    s = re.sub(r"\s*—\s*", "—", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def zone_of(x: float, anchors: list[float]) -> tuple[int, str] | None:
    """Возвращает (номер колонки, 'vol'|'page') по координате слова."""
    for i, a in enumerate(anchors):
        if i % 2:
            # 5-е издание: цифры выровнены влево, номер тома — ещё левее
            if a - 24 <= x <= a - 11.5:
                return i, "vol"
            if a - 11.5 <= x <= a + 20:
                return i, "page"
        else:
            # 4-е издание: цифры выровнены вправо
            if a - 18 <= x <= a - 10:
                return i, "vol"
            if a - 9 <= x <= a + 13:
                return i, "page"
    return None


def main() -> int:
    xml = Path(sys.argv[1]) if len(sys.argv) > 1 else \
        CMP / "work" / "tbl_bbox_full.xml"
    if not xml.exists():
        print(f"нет файла {xml}")
        return 1
    root = ET.parse(xml).getroot()
    pages = [e for e in root.iter() if e.tag.endswith("page")]
    print(f"страниц: {len(pages)}")

    all_words = [words_of(p) for p in pages]
    even_good = []
    odd_good = []
    for pi, ws in enumerate(all_words):
        a = header_anchors(ws)
        if a:
            (even_good if pi % 2 == 0 else odd_good).append(a)
    all_good = even_good + odd_good
    med_all = [statistics.median(a[k] for a in all_good) for k in range(6)] if all_good else []
    med_even = [statistics.median(a[k] for a in even_good) for k in range(6)] if even_good else med_all
    med_odd = [statistics.median(a[k] for a in odd_good) for k in range(6)] if odd_good else med_all
    print(f"страниц с читаемым заголовком: {len(all_good)} из {len(pages)}")

    records: list[dict] = []
    cur_v4: int | None = None
    cur_v5: int | None = None
    prev_p4: int | None = None
    prev_p5: int | None = None
    fallback = 0
    for pi, ws in enumerate(all_words):
        anchors = header_anchors(ws)
        head_text = " ".join(
            txt for _, _, yc, txt in sorted(ws, key=lambda t: (t[2], t[0])) if yc < 35
        )
        if not TABLE_HEAD_RE.search(head_text) and not anchors:
            continue
        med = med_even if pi % 2 == 0 else med_odd
        if not anchors:
            anchors = med
            fallback += 1
        elif med:
            anchors = [med[k] if abs(anchors[k] - med[k]) > 6.0 else anchors[k]
                       for k in range(6)]
        data = [w for w in ws if w[2] > Y_MIN]
        rows = cluster_rows(data)
        cols: list[dict] = [{"vol": [], "page": []} for _ in range(6)]
        for r in rows:
            per_col: list[list] = [[] for _ in range(6)]
            per_vol: list[list] = [[] for _ in range(6)]
            for x0, x1, yc, txt in r["items"]:
                z = zone_of(x0, anchors)
                if z:
                    (per_vol if z[1] == "vol" else per_col)[z[0]].append(
                        (x0, x1, txt))
            for i in range(6):
                if per_vol[i]:
                    cols[i]["vol"].append((r["y"], per_vol[i]))
                if per_col[i]:
                    cols[i]["page"].append((r["y"], per_col[i]))
        # номер тома: одиночное малое число; номер может меняться
        # посреди страницы, поэтому запоминаем события «строка → том»
        vol_events: list[list[tuple[float, int]]] = [[] for _ in range(6)]
        for i in range(6):
            for y, toks in cols[i]["vol"]:
                txts = sorted({t for _, _, t in toks})
                parsed = [v for t in txts if (v := parse_vol_num(t)) is not None]
                if len(parsed) == 1:
                    vol_events[i].append((y, parsed[0]))
            # маркер, прилипший к соседней полосе, — переносим
            j = i - 1
            if j >= 0 and cols[j]["page"]:
                y, toks = cols[j]["page"][-1]
                toks = sorted(toks)
                if len(toks) == 1 and len(cols[j]["page"]) > 1:
                    v = parse_vol_num(toks[0][2])
                    if v is not None:
                        prev = sorted(cols[j]["page"][-2][1])
                        if toks[0][0] - max(t[0] for t in prev) > 6:
                            vol_events[i].append((y, v))
                            cols[j]["page"].pop()
            vol_events[i].sort()
        # ячейки: по строкам, затем склейка перенесённых ячеек
        band_rows: list[list[tuple[float, str]]] = []
        for i in range(6):
            seq = [(y, cell_of(toks)) for y, toks in cols[i]["page"]]
            merged: list[tuple[float, str]] = []
            for y, txt in seq:
                if merged and merged[-1][1].endswith("—") \
                        and re.match(r"^\d", txt):
                    py, ptxt = merged[-1]
                    merged[-1] = (py, ptxt + txt)
                else:
                    merged.append((y, txt))
            band_rows.append(merged)
        # последовательный перенос номеров томов между парами: 0 → 1 → 2 → след. стр.
        for pair_i in range(3):
            lband, rband = pair_i * 2, pair_i * 2 + 1
            left, right = band_rows[lband], band_rows[rband]
            lvol: list[int | None] = []
            ev4_idx = 0
            evs4 = vol_events[lband]
            for li, (y, lt) in enumerate(left):
                had_new_ev4 = False
                while ev4_idx < len(evs4) and evs4[ev4_idx][0] <= y + ROW_TOL:
                    ev_v = evs4[ev4_idx][1]
                    ev4_idx += 1
                    if ev_v <= 45 and (cur_v4 is None or cur_v4 <= ev_v <= cur_v4 + 2):
                        cur_v4 = ev_v
                        had_new_ev4 = True
                m4 = re.match(r"^(\d+)(?:\s*[,—–-]\s*\d+)?$", lt.strip())
                if m4:
                    cur_p4 = int(m4.group(1))
                    if not had_new_ev4 and prev_p4 is not None and prev_p4 > 100 and cur_p4 <= 15:
                        ok_reset = (li == len(left) - 1)
                        if not ok_reset:
                            for _, nlt in left[li + 1:li + 3]:
                                nm4 = re.match(r"^(\d+)(?:\s*[,—–-]\s*\d+)?$", nlt.strip())
                                if nm4 and cur_p4 <= int(nm4.group(1)) <= 25:
                                    ok_reset = True
                                    break
                        if ok_reset and cur_v4 is not None and cur_v4 < 45:
                            cur_v4 += 1
                    prev_p4 = cur_p4
                lvol.append(cur_v4)

            rvol: list[int | None] = []
            ev5_idx = 0
            evs5 = vol_events[rband]
            for ry, rt in right:
                m5 = re.match(r"^(\d+)", rt.strip())
                cur_p5 = int(m5.group(1)) if m5 else None
                while ev5_idx < len(evs5) and evs5[ev5_idx][0] <= ry + ROW_TOL:
                    ev_v = evs5[ev5_idx][1]
                    ev5_idx += 1
                    if (ev_v == 1 and cur_v5 is not None and cur_v5 >= 10
                            and cur_p5 is not None and prev_p5 is not None
                            and abs(cur_p5 - prev_p5) <= 10):
                        continue
                    cur_v5 = ev_v
                if cur_p5 is not None:
                    prev_p5 = cur_p5
                rvol.append(cur_v5)

            used = set()
            for li, (y, lt) in enumerate(left):
                best = None
                for k, (ry, rt) in enumerate(right):
                    if k in used:
                        continue
                    d = abs(ry - y)
                    if d <= ROW_TOL and (best is None or d < best[0]):
                        best = (d, k, rt)
                rt = ""
                rv = None
                if best:
                    used.add(best[1])
                    rt = best[2]
                    rv = rvol[best[1]]
                records.append({
                    "pdf_page": pi + 630, "pair": pair_i + 1,
                    "vol4": lvol[li], "pages4": lt,
                    "vol5": rv, "pages5": rt,
                })
            for k, (ry, rt) in enumerate(right):
                if k not in used:
                    records.append({
                        "pdf_page": pi + 630, "pair": pair_i + 1,
                        "vol4": None, "pages4": "",
                        "vol5": rvol[k], "pages5": rt,
                    })

    with (CMP / "tablica_4_5.tsv").open("w", encoding="utf-8") as fh:
        fh.write("том_4\tстр_4\tтом_5\tстр_5\tлист_pdf\tпара\n")
        for r in records:
            fh.write(f"{r['vol4'] or ''}\t{r['pages4']}\t{r['vol5'] or ''}\t"
                     f"{r['pages5']}\t{r['pdf_page']}\t{r['pair']}\n")
    print(f"строк таблицы: {len(records)} "
          f"(страниц с запасным заголовком: {fallback})")
    v4 = sorted({r["vol4"] for r in records if r["vol4"]})
    v5 = sorted({r["vol5"] for r in records if r["vol5"]})
    print(f"  томов 4-го изд.: {len(v4)} — {v4}")
    print(f"  томов 5-го изд.: {len(v5)}")
    print(f"  -> {CMP / 'tablica_4_5.tsv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
