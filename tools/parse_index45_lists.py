#!/usr/bin/env python3
"""Разбор справочного тома 4-го издания ПССЛ: четыре редакционных списка.

Справочный том 4-го издания (Алфавитный указатель к произведениям, вошедшим
в ПССЛ) содержит четыре списка, подготовленные редакцией:

  1. СПИСОК РАБОТ И ДОКУМЕНТОВ, ВПЕРВЫЕ ОПУБЛИКОВАННЫХ В ПССЛ КАК
     ПРОИЗВЕДЕНИЯ В. И. ЛЕНИНА — работы, авторство которых было доказано
     исследовательским путём;
  2. СПИСОК РАБОТ И ДОКУМЕНТОВ В. И. ЛЕНИНА, ВПЕРВЫЕ ОПУБЛИКОВАННЫХ
     НА РУССКОМ ЯЗЫКЕ В ПССЛ;
  3. СПИСОК РАБОТ, РЕДАКЦИОННЫЕ ЗАГОЛОВКИ И ДАТЫ НАПИСАНИЯ КОТОРЫХ
     УТОЧНЕНЫ В ПССЛ (ПО СРАВНЕНИЮ С 4 ИЗДАНИЕМ);
  4. СПИСОК ДОКУМЕНТОВ, ВХОДИВШИХ В ПРЕДЫДУЩИЕ ИЗДАНИЯ И НЕ ВКЛЮЧЁННЫЕ
     В ПССЛ — три раздела: ошибочно приписанные Ленину, подписанные
     Лениным, написанные Лениным.

Список 4 — прямой ответ на вопрос, что выпало из корпуса при переходе
от ранних изданий к 5-му.

Результаты:
  compare/index45_list1_new_in_ed5.tsv    — впервые опубликованы в 5-м издании
  compare/index45_list2_first_russian.tsv — впервые на русском языке в ПССЛ
  compare/index45_list3_retitled.tsv      — уточнены заголовки и даты
  compare/index45_list4_not_included.tsv  — вошли в 1—4 издания, но не в ПССЛ
  compare/index45_lists.md                — сводный отчёт
"""
from __future__ import annotations

import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
SRC = ROOT / "text" / "izdanie_4" / "alfavitny_ukazatel.txt"

# ── заголовки разделов ───────────────────────────────────────────────────────
H_L1 = "СПИСОК РАБОТ И ДОКУМЕНТОВ,\nВПЕРВЫЕ ОПУБЛИКОВАННЫХ"
H_L2 = "СПИСОК РАБОТ И ДОКУМЕНТОВ\nВ. И. ЛЕНИНА, ВПЕРВЫЕ ОПУБЛИКОВАННЫХ"
H_L3 = "СПИСОК РАБОТ И ДОКУМЕНТОВ В. И. ЛЕНИНА,\nРЕДАКЦИОННЫЕ ЗАГОЛОВКИ"
H_L4 = "СПИСОК ДОКУМЕНТОВ,\nВХОДИ"
H_SUB_ERR = "ДОКУМЕНТЫ, ОШИБОЧНО"
H_SUB_SIGN = "ДОКУМЕНТЫ, ПОДПИСАННЫЕ"
H_SUB_WRIT = "ДОКУМЕНТЫ, НАПИСАННЫЕ"

ROMAN_VAL = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "M": 1000}
# кириллические омоглифы римских цифр в OCR: И=I, С=C, Х=X, Л=L, В=V
ROMAN_CYR = {"И": "I", "С": "C", "Х": "X", "Л": "L", "В": "V", "М": "M", "І": "I"}
ROMAN_CHARS = "".join(sorted(set(ROMAN_VAL) | set(ROMAN_CYR)))


def roman_to_int(s: str) -> int | None:
    s = "".join(ROMAN_CYR.get(c, c) for c in s.upper())
    if not s or any(c not in ROMAN_VAL for c in s):
        return None
    total = 0
    prev = 0
    for c in reversed(s):
        v = ROMAN_VAL[c]
        total += -v if v < prev else v
        prev = max(prev, v)
    return total


# ссылка вида «5 изд., 26, 96—97», «1 изд., XII, ч. II, 175—180»,
# «2-3 изд., XXIX, 85—87», «4 изд., 30, 142—144».
# Номера страниц нередко теряют тире («531 536»), том и страницы могут
# отсутствовать («1 изд.,») — поэтому все части, кроме номера издания,
# необязательны.
REF_RE = re.compile(
    r"(?<![\d(\[])(?P<ed>[0-9IVX]{1,2}(?:\s*[-—–]\s*[0-9]{1,2})?)\s*"
    r"(?P<w>[а-яё]{1,2}\s?[а-яё]{0,1}д)\s*[.,;]*\s*"
    rf"(?P<vol>[{ROMAN_CHARS}]{{1,6}}|\d{{1,2}})?\s*"
    rf"(?:[,;]\s*ч\.\s*(?P<part>[{ROMAN_CHARS}]{{1,3}}|[12]))?\s*"
    r"[,;]?\s*"
    r"(?P<p1>\d{1,4})?"
    r"(?:(?:[—–\-]\s*|\s+)(?P<p2>\d{1,4}))?",
    re.IGNORECASE)

ROMAN_ED = {"I": "1", "V": "5", "X": "10"}
DASH_ONLY = re.compile(r"^[\s—–\-–—.…·]*$")


def find_line(lines: list[str], needle: str, start: int = 0) -> int:
    for i in range(start, len(lines)):
        if lines[i].startswith(needle):
            return i
    return -1


def norm(s: str) -> str:
    s = s.replace("­", "").replace("¬", " ")
    s = re.sub(r"-\s*\n\s*", "", s)          # переносы по слогам
    s = re.sub(r"[ \t]+", " ", s)
    # выкинуть строки-разделители вёрстки (тире, точки)
    keep = []
    for ln in s.split("\n"):
        if DASH_ONLY.match(ln):
            continue
        keep.append(ln)
    return "\n".join(keep)


def parse_refs(text: str) -> list[dict]:
    """Все ссылки на издания в тексте."""
    out = []
    for m in REF_RE.finditer(text):
        w = re.sub(r"\s+", "", m.group("w")).lower()
        if not w.endswith("д"):          # не «изд.» — пропуск
            continue
        vol_s = m.group("vol")
        if vol_s and re.fullmatch(r"\d{1,2}", vol_s):
            vol = int(vol_s)
        elif vol_s:
            vol = roman_to_int(vol_s)
        else:
            vol = None
        if vol is not None and not (1 <= vol <= 60):
            vol = None
        part = m.group("part")
        part_i = None
        if part:
            part_i = int(part) if re.fullmatch(r"[12]", part) else roman_to_int(part)
        ed_s = re.sub(r"\s+", "", m.group("ed"))
        if "-" not in ed_s and ed_s in ROMAN_ED:
            ed_s = ROMAN_ED[ed_s]
        p1 = int(m.group("p1")) if m.group("p1") else None
        p2 = int(m.group("p2")) if m.group("p2") else None
        end = m.end()
        if p1 is not None and p2 is not None and not (0 < p2 - p1 <= 15):
            # «531 536» — диапазон страниц; если не похоже, оставляем одну
            p2 = None
            end = m.end("p1")
        elif p2 is None and p1 is not None:
            p2 = p1
        if p1 is None and vol is None and "-" not in ed_s:
            # «1 изд.» без тома и страниц — ссылка-заглушка
            pass
        out.append({
            "pos": m.start(), "end": end, "ed": ed_s, "vol": vol,
            "part": part_i, "p1": p1, "p2": p2,
        })
    return out


HEADER_PREFIXES = [
    "ДОКУМЕНТЫ, ОШИБОЧНО ПРИПИСАННЫЕ В. И. Л Е Н И Н У",
    "ДОКУМЕНТЫ, ПОДПИСАННЫЕ В. И. ЛЕНИНЫМ",
    "ДОКУМЕНТЫ, ПОДПИСАННЫЕ В. И. ЛЕНИ И ЫМ",
    "ДОКУМЕНТЫ, НАПИСАННЫЕ В. И. ЛЕНИНЫМ",
    "ДОКУМЕНТОВ, НАПИСАННЫЕ В. И. ЛЕНИНЫМ",
]


def clean_title(s: str) -> str:
    t = re.sub(r"\s+", " ", s).strip(" .—–-\n")
    for h in HEADER_PREFIXES:
        if t.startswith(h):
            t = t[len(h):].strip(" .—–-")
    # хвост от «разорванной» предыдущей ссылки: «536. Извещение…»
    t = re.sub(r"^\d{2,4}\.\s+", "", t)
    return t.strip()


PAGES_RE = re.compile(r"(?<![\d])(\d{1,4})\s*[—–\-]\s*(\d{1,4})(?!\d)")
REF_START_RE = re.compile(r"\d\s*[а-яё]{1,2}\s?[а-яё]{0,1}д", re.IGNORECASE)


def _ref_from(assembled: str) -> tuple[dict | None, str]:
    """Разбирает собранный фрагмент с ссылкой; возвращает (ссылка, остаток)."""
    m = REF_RE.search(assembled)
    if not m:
        return None, assembled
    ed_s = re.sub(r"\s+", "", m.group("ed"))
    if "-" not in ed_s and ed_s in ROMAN_ED:
        ed_s = ROMAN_ED[ed_s]
    vol_s = m.group("vol")
    if vol_s and re.fullmatch(r"\d{1,2}", vol_s):
        vol = int(vol_s)
    elif vol_s:
        vol = roman_to_int(vol_s)
    else:
        vol = None
    if vol is not None and not (1 <= vol <= 60):
        vol = None
    part = m.group("part")
    part_i = int(part) if part and re.fullmatch(r"[12]", part) else (
        roman_to_int(part) if part else None)
    p1 = int(m.group("p1")) if m.group("p1") else None
    p2 = int(m.group("p2")) if m.group("p2") else None
    rest = assembled[m.end():]
    if p1 is not None and p2 is not None and not (0 < p2 - p1 <= 15):
        p2 = None
    if p1 is None:
        pm = PAGES_RE.search(rest)
        if pm:
            p1, p2 = int(pm.group(1)), int(pm.group(2))
            rest = rest[:pm.start()] + " " + rest[pm.end():]
        else:
            pm = re.search(r"(?<![\d])(\d{1,4})\s*\.(?!\d)", rest)
            if pm:
                p1 = p2 = int(pm.group(1))
                rest = rest[:pm.start()] + " " + rest[pm.end():]
    elif p2 is None:
        p2 = p1
    ref = {"ed": ed_s, "vol": vol, "part": part_i, "p1": p1, "p2": p2}
    extra = (assembled[:m.start()] + " " + rest).strip()
    return ref, extra


def slice_entries(text: str) -> list[dict]:
    """Делит текст на записи: заголовок + ссылки.

    Список набран в две колонки, и OCR перемешивает их, поэтому разбор
    идёт по строкам: строка со словом «изд» начинает ссылку; недостающие
    части ссылки добираются из следующих строк.
    """
    lines = text.split("\n")
    entries: list[dict] = []
    title_parts: list[str] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if REF_START_RE.search(ln):
            parts = [ln]
            j = i + 1
            while j < len(lines) and len(parts) < 4:
                ref, _ = _ref_from(" ".join(parts))
                if ref and ref["vol"] and ref["p1"]:
                    break
                parts.append(lines[j])
                j += 1
            ref, extra = _ref_from(" ".join(parts))
            if ref:
                title = clean_title(" ".join(title_parts + [extra]))
                entries.append({"title": title, "refs": [ref]})
                title_parts = []
                i = j
                continue
        title_parts.append(ln)
        i += 1
    if title_parts:
        title = clean_title(" ".join(title_parts))
        if title:
            entries.append({"title": title, "refs": []})
    return entries


def fmt_refs(refs: list[dict]) -> str:
    out = []
    for r in refs:
        s = f"{r['ed']} изд."
        if r["vol"]:
            s += f", т. {r['vol']}"
        if r["part"]:
            s += f", ч. {r['part']}"
        if r["p1"]:
            s += f", с. {r['p1']}"
            if r["p2"] and r["p2"] != r["p1"]:
                s += f"—{r['p2']}"
        out.append(s)
    return "; ".join(out)


# ── сопоставление с указателем 5-го издания ─────────────────────────────────

MONTHS = ("Январ|Феврал|Март|Апрел|Ма[йя]|Июн|Июл|Август|Сентябр|Октябр|Ноябр|Декабр")
DATE_RE = re.compile(
    rf"(?:\b\d{{1,2}}\s*(?:\([^)]{{1,12}}\)\s*)?(?:{MONTHS})[а-яё]*\b|"
    rf"\b(?:{MONTHS})[а-яё]*\b|\b(?:19|20)\d{{2}}\s*г\b|\b(?:Ранее|Позднее|Не позднее)\b)",
    re.IGNORECASE)


def short_title(title: str) -> str:
    """Название без даты."""
    t = re.sub(r"\s+", " ", title).strip()
    m = DATE_RE.search(t)
    if m and m.start() > 3:
        t = t[:m.start()]
    t = t.strip(" .,—–-")
    # отбросить «хвост» следующей записи, если он слипся
    return t


class Ed5Index:
    """Поиск произведения по указателю 5-го издания (index/works.json)."""

    def __init__(self, path: Path):
        works = json.loads(path.read_text(encoding="utf-8"))
        self.items: list[dict] = []
        for w in works:
            t = w["title"].strip()
            if len(t) < 8:
                continue
            low = t.lower().replace("ё", "е")
            norm = re.sub(r"[^0-9a-zа-я]+", "", low)
            if len(norm) < 6:
                continue
            words = re.findall(r"[0-9a-zа-я]{4,}", low)
            self.items.append({"title": t, "vol": w["volume"], "page": w.get("page", ""),
                               "norm": norm, "words": set(words)})
        self.inv: dict[str, list[int]] = {}
        for i, it in enumerate(self.items):
            for w in it["words"]:
                self.inv.setdefault(w, []).append(i)

    def find(self, title: str, cut: float = 0.74) -> dict | None:
        low = title.lower().replace("ё", "е")
        norm = re.sub(r"[^0-9a-zа-я]+", "", low)
        if len(norm) < 6:
            return None
        words = list(dict.fromkeys(re.findall(r"[0-9a-zа-я]{4,}", low)))
        counts: dict[int, int] = {}
        for w in words:
            bucket = self.inv.get(w)
            if not bucket or len(bucket) > 3000:
                continue
            for i in bucket:
                counts[i] = counts.get(i, 0) + 1
        best, best_r = None, 0.0
        for i in counts:
            it = self.items[i]
            r = SequenceMatcher(None, norm, it["norm"]).ratio()
            if r > best_r:
                best_r, best = r, it
        if best is not None and best_r >= cut:
            return {**best, "score": round(best_r, 3)}
        return None


def main() -> int:
    raw = SRC.read_text(encoding="utf-8", errors="replace")
    lines = raw.split("\n")

    i_l1 = find_line(lines, "СПИСОК РАБОТ И ДОКУМЕНТОВ,")
    i_l2 = find_line(lines, "СПИСОК РАБОТ И ДОКУМЕНТОВ")
    # второй «СПИСОК РАБОТ И ДОКУМЕНТОВ» — заголовок списка 2
    i_l2 = find_line(lines, "СПИСОК РАБОТ И ДОКУМЕНТОВ", i_l1 + 1)
    i_l3 = find_line(lines, "СПИСОК РАБОТ И ДОКУМЕНТОВ В. И. ЛЕНИНА,")
    i_l4 = find_line(lines, "СПИСОК ДОКУМЕНТОВ,")
    i_next = find_line(lines, "СПИСОК ДОКУМЕНТОВ И ПИСЕМ,")
    print(f"  разделы: L1={i_l1} L2={i_l2} L3={i_l3} L4={i_l4} конец={i_next}")

    sections = {
        "1": (i_l1, i_l2),
        "2": (i_l2, i_l3),
        "4": (i_l4, i_next),
    }

    parsed: dict[str, list[dict]] = {}
    for key, (a, b) in sections.items():
        text = norm("\n".join(lines[a:b]))
        ents = slice_entries(text)
        parsed[key] = ents
        print(f"  список {key}: записей {len(ents)}")

    # ── список 4: три раздела ────────────────────────────────────────────────
    text4 = norm("\n".join(lines[i_l4:i_next]))
    subs = {
        "ошибочно приписаны": (find_line(lines, H_SUB_ERR, i_l4),
                               find_line(lines, H_SUB_SIGN, i_l4)),
        "подписаны Лениным": (find_line(lines, H_SUB_SIGN, i_l4),
                              find_line(lines, H_SUB_WRIT, i_l4)),
        "написаны Лениным": (find_line(lines, H_SUB_WRIT, i_l4), i_next),
    }
    l4_rows: list[dict] = []
    for sub, (a, b) in subs.items():
        if a < 0 or b < 0:
            continue
        t = norm("\n".join(lines[a:b]))
        for e in slice_entries(t):
            if not e["title"]:
                continue
            l4_rows.append({"razdel": sub, "title": e["title"],
                            "refs": fmt_refs(e["refs"]), "reflist": e["refs"]})

    # ── сохранение ──────────────────────────────────────────────────────────
    idx5 = Ed5Index(ROOT / "index" / "works.json")

    def enrich(ents: list[dict]) -> list[dict]:
        out = []
        for e in ents:
            st = short_title(e["title"])
            hit = idx5.find(st) if st else None
            out.append({"title": e["title"], "short": st,
                        "refs": fmt_refs(e["refs"]),
                        "ed5_title": hit["title"] if hit else "",
                        "ed5_vol": hit["vol"] if hit else "",
                        "ed5_page": hit["page"] if hit else "",
                        "score": hit["score"] if hit else 0.0})
        return out

    l1 = enrich(parsed["1"])
    l2 = enrich(parsed["2"])

    with (CMP / "index45_list1_new_in_ed5.tsv").open("w", encoding="utf-8") as fh:
        fh.write("название\tкраткое_название\tв_5м_издании\tтом_5\tстр_5\tссылка\tсходство\n")
        for r in l1:
            fh.write(f"{r['title']}\t{r['short']}\t{r['ed5_title']}\t{r['ed5_vol']}\t"
                     f"{r['ed5_page']}\t{r['refs']}\t{r['score']}\n")

    with (CMP / "index45_list2_first_russian.tsv").open("w", encoding="utf-8") as fh:
        fh.write("название\tкраткое_название\tв_5м_издании\tтом_5\tстр_5\tссылка\tсходство\n")
        for r in l2:
            fh.write(f"{r['title']}\t{r['short']}\t{r['ed5_title']}\t{r['ed5_vol']}\t"
                     f"{r['ed5_page']}\t{r['refs']}\t{r['score']}\n")

    with (CMP / "index45_list4_not_included.tsv").open("w", encoding="utf-8") as fh:
        fh.write("раздел\tназвание\tссылка\n")
        for r in l4_rows:
            fh.write(f"{r['razdel']}\t{r['title']}\t{r['refs']}\n")

    (CMP / "index45_list4_not_included.json").write_text(
        json.dumps(l4_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── сводный отчёт ───────────────────────────────────────────────────────
    md = ["# Списки справочного тома 4-го издания ПССЛ\n",
          "Справочный том «Алфавитный указатель к произведениям, вошедшим в ПССЛ»",
          "(4-е издание) содержит четыре редакционных списка.  Ниже — их разбор.\n",
          f"\n## Список 1. Впервые опубликованы в ПССЛ как произведения Ленина\n",
          f"Записей: **{len(l1)}**; найдено в указателе 5-го издания: "
          f"**{sum(1 for r in l1 if r['ed5_title'])}**.\n",
          "| Произведение | Место в 5-м издании |", "|---|---|"]
    for r in l1:
        md.append(f"| {r['short'][:120] or r['title'][:120]} | "
                  f"т. {r['ed5_vol']}, с. {r['ed5_page']} |")

    md.append(f"\n\n## Список 2. Впервые опубликованы на русском языке в ПССЛ\n")
    md.append(f"Записей: **{len(l2)}**; найдено в указателе 5-го издания: "
              f"**{sum(1 for r in l2 if r['ed5_title'])}**.\n")
    md.append("| Произведение | Место в 5-м издании |")
    md.append("|---|---|")
    for r in l2:
        md.append(f"| {r['short'][:120] or r['title'][:120]} | "
                  f"т. {r['ed5_vol']}, с. {r['ed5_page']} |")

    md.append(f"\n\n## Список 4. Входили в 1—4 издания, но не включены в ПССЛ\n")
    md.append(f"Записей: **{len(l4_rows)}**.\n")
    for sub in ("ошибочно приписаны", "подписаны Лениным", "написаны Лениным"):
        rows = [r for r in l4_rows if r["razdel"] == sub]
        md.append(f"\n### {sub.capitalize()} — {len(rows)}\n")
        md.append("| Произведение | Где было напечатано |")
        md.append("|---|---|")
        for r in rows:
            md.append(f"| {r['title'][:140]} | {r['refs']} |")

    (CMP / "index45_lists.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"  -> {CMP / 'index45_lists.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
