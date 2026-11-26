#!/usr/bin/env python3
"""Сопоставление изданий сочинений В. И. Ленина.

Издания в проекте:
  1-е (1920-1927) — 20 томов в 26 книгах, text/izdanie_1
  2-е (1925-1934) — 30 томов,               text/izdanie_2
  4-е (1941-1967) — 45 томов + указатель,  text/izdanie_4
  5-е (1958-1966) — 55 томов,              text/tom_NN.txt + index/works.json

Для 5-го издания список произведений уже разобран (index/works.json —
заголовки из HTML-разметки uaio.ru). Для 1-го, 2-го и 4-го заголовки
выделяются из текстов томов детекцией прописных строк (tools/edlib.py).

Результаты:
  compare/works_ed{1,2,4}.tsv   — произведения ранних изданий
  compare/match_ed{N}_ed5.tsv   — сопоставленные пары (с оценкой близости)
  compare/only_ed{N}.tsv        — есть в раннем издании, не найдено в 5-м
  compare/only_ed5.tsv          — есть в 5-м, не найдено в раннем
  compare/otlichiya_izdaniy.md  — сводный отчёт
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from edlib import find_headings, norm_title, title_key  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
CMP.mkdir(parents=True, exist_ok=True)

# порог близости названий для автоматического сопоставления
SIM_THRESHOLD = 0.82

# заголовки 5-го издания, которые не являются самостоятельными произведениями
JUNK5 = re.compile(
    r"^(К\s+ПРЕДИСЛОВИЮ|ПРЕДИСЛОВИЕ|ВВЕДЕНИЕ|УКАЗАТЕЛЬ|ПРИМЕЧАНИЯ|"
    r"ПРИМЕЧАНИЯ\s+И\s+ССЫЛКИ|ЛИТЕРАТУРА|СПИСОК|ПОСЛЕСЛОВИЕ|ПРИЛОЖЕНИЕ|"
    r"БИБЛИОГРАФИЯ|ЛЕНИНСКИЙ\s+АРХИВ|ПРОИЗВЕДЕНИЯ,?\s+НАПИСАННЫЕ.*)$",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# загрузка
# ---------------------------------------------------------------------------

def load_ed5() -> list[dict]:
    path = ROOT / "index" / "works.json"
    works = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for w in works:
        title = w["title"].strip()
        if not title or len(title) < 8:
            continue
        if JUNK5.match(title):
            continue
        key = title_key(title)
        if not key:
            continue
        if key not in out or w["volume"] < out[key]["volume"]:
            out[key] = {"title": title, "volume": w["volume"],
                        "page": w.get("page", ""), "line": w.get("line", ""),
                        "key": key}
    return sorted(out.values(), key=lambda x: (x["volume"], x["line"]))


def load_edition(dirname: str, label: str) -> list[dict]:
    """Заголовки из всех томов одного раннего издания."""
    base = ROOT / "text" / dirname
    files = sorted(base.glob("tom_*.txt"))
    found: dict[str, dict] = {}
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        heads = find_headings(text)
        for h in heads:
            title = h["title"]
            key = title_key(title)
            if not key or len(key) < 8:
                continue
            rec = found.get(key)
            if rec is None:
                found[key] = {"title": title, "file": f.name, "line": h["line"],
                              "key": key, "edition": label}
    return sorted(found.values(), key=lambda x: (x["file"], x["line"]))


# ---------------------------------------------------------------------------
# сопоставление
# ---------------------------------------------------------------------------

def build_index(items: list[dict]) -> dict[str, list[dict]]:
    """Инвертированный индекс по значимым словам названий."""
    idx: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        for tok in set(it["key"].split()):
            if len(tok) >= 4:
                idx[tok].append(it)
    return idx


def match(a_items: list[dict], b_items: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Сопоставляет два списка произведений.

    Возвращает (пары, только_в_a, только_в_b).
    """
    b_index = build_index(b_items)
    b_by_key = {it["key"]: it for it in b_items}
    pairs: list[dict] = []
    only_a: list[dict] = []
    used_b: set[str] = set()

    for a in a_items:
        if a["key"] in b_by_key:
            b = b_by_key[a["key"]]
            pairs.append({"a": a, "b": b, "sim": 1.0, "method": "exact"})
            used_b.add(b["key"])
            continue
        # кандидаты по общим редким словам
        cands: dict[str, dict] = {}
        for tok in set(a["key"].split()):
            if len(tok) < 4:
                continue
            lst = b_index.get(tok, [])
            if len(lst) > 400:      # слишком частотное слово — пропускаем
                continue
            for it in lst:
                cands[it["key"]] = it
        best, best_sim = None, 0.0
        for it in cands.values():
            s = _ratio(a["key"], it["key"])
            if s > best_sim:
                best, best_sim = it, s
        if best is not None and best_sim >= SIM_THRESHOLD:
            pairs.append({"a": a, "b": best, "sim": round(best_sim, 3),
                          "method": "fuzzy"})
            used_b.add(best["key"])
        else:
            only_a.append(a)

    only_b = [b for b in b_items if b["key"] not in used_b]
    return pairs, only_a, only_b


def _ratio(a: str, b: str) -> float:
    from difflib import SequenceMatcher
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------------------
# отчёт
# ---------------------------------------------------------------------------

def write_tsv(path: Path, header: list[str], rows: list[list]) -> None:
    out = ["\t".join(header)]
    for r in rows:
        out.append("\t".join(str(x).replace("\t", " ").replace("\n", " ")
                             for x in r))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def main() -> int:
    print("== загрузка 5-го издания ==", flush=True)
    ed5 = load_ed5()
    print(f"   произведений: {len(ed5)}")

    editions = {}
    for dirname, label in (("izdanie_1", "1-е"), ("izdanie_2", "2-е"),
                           ("izdanie_4", "4-е")):
        items = load_edition(dirname, label)
        editions[label] = items
        print(f"== {label} издание: заголовков {len(items)} ==", flush=True)
        write_tsv(CMP / f"works_{dirname}.tsv",
                  ["издание", "файл", "строка", "название", "ключ"],
                  [[it["edition"], it["file"], it["line"], it["title"], it["key"]]
                   for it in items])

    report: list[str] = []
    report.append("# Сопоставление изданий сочинений В. И. Ленина\n")
    report.append("## Что в проекте\n")
    report.append("| Издание | Тома | Файлы | Произведений (извлечено) |")
    report.append("|---|---|---:|---:|")
    report.append("| 1-е (1920—1927) | 20 (26 книг) | `text/izdanie_1/` | %d |"
                  % len(editions["1-е"]))
    report.append("| 2-е (1925—1934) | 30 | `text/izdanie_2/` | %d |"
                  % len(editions["2-е"]))
    report.append("| 4-е (1941—1967) | 45 + указатель | `text/izdanie_4/` | %d |"
                  % len(editions["4-е"]))
    report.append("| 5-е (1958—1966) | 55 | `text/tom_NN.txt` | %d |" % len(ed5))
    report.append("")

    summary = []
    for label in ("1-е", "2-е", "4-е"):
        pairs, only_early, only5 = match(editions[label], ed5)
        n = len(editions[label])
        exact = sum(1 for p in pairs if p["method"] == "exact")
        report.append(f"## {label} издание ↔ 5-е издание\n")
        report.append(f"* произведений в {label} издании: **{n}**")
        report.append(f"* найдено в 5-м издании: **{len(pairs)}** "
                      f"(точно: {exact}, приблизительно: {len(pairs) - exact})")
        report.append(f"* нет в 5-м издании: **{len(only_early)}**")
        report.append(f"* есть в 5-м, но не найдено в {label} издании: "
                      f"**{len(only5)}**\n")
        summary.append((label, n, len(pairs), exact, len(only_early), len(only5)))

        write_tsv(CMP / f"match_{dirname}_ed5.tsv",
                  ["издание_раннее", "название_раннее", "файл", "строка",
                   "издание_5", "название_5", "том_5", "стр_5", "сходство", "метод"],
                  [[label, p["a"]["title"], p["a"]["file"], p["a"]["line"],
                    "5-е", p["b"]["title"], p["b"]["volume"], p["b"]["line"],
                    p["sim"], p["method"]] for p in pairs])
        write_tsv(CMP / f"only_{dirname}.tsv",
                  ["издание", "файл", "строка", "название"],
                  [[label, it["file"], it["line"], it["title"]] for it in only_early])
        write_tsv(CMP / f"only_{dirname}_in_ed5.tsv",
                  ["издание", "название", "том", "строка"],
                  [["5-е", it["title"], it["volume"], it["line"]] for it in only5])

        if only_early:
            report.append(f"### Произведения {label} издания, не найденные в 5-м "
                          f"(первые 100 из {len(only_early)})\n")
            report.append("| Файл | Стр. | Название |")
            report.append("|---|---:|---|")
            for it in only_early[:100]:
                report.append(f"| {it['file']} | {it['line']} | "
                              f"{it['title'].replace('|', '/')} |")
            report.append("")

    (CMP / "otlichiya_izdaniy.md").write_text("\n".join(report), encoding="utf-8")
    print("\n== сводка ==")
    for label, n, matched, exact, only_early, only5 in summary:
        print(f"  {label}: работ {n:5d} | найдено в 5-м {matched:5d} "
              f"(точно {exact:5d}) | нет в 5-м {only_early:4d} | "
              f"только в 5-м {only5:5d}")
    print(f"\n  -> {CMP / 'otlichiya_izdaniy.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
