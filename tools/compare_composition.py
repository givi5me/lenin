#!/usr/bin/env python3
"""Сравнение состава ранних изданий ПССЛ с 5-м изданием.

Источники перечней произведений:
  1-е издание — систематический указатель 1924 г. (compare/index1_entries.json)
                 и сами тома (compare/ed1_works.json — заголовки как напечатаны);
  2-е издание — заголовки, распознанные в томах (compare/works_izdanie_2.tsv);
  4-е издание — алфавитный указатель (compare/index45_works.json), где для
                 каждого произведения даны ссылки на 4-е и 5-е издания;
  5-е издание — указатель работ (index/works.json, построен по разметке
                 html-версии uaio.ru).

Сопоставление — по нормализованному названию: точное совпадение либо
нечёткое (близость названий по difflib и доля общих слов).

Результаты:
  compare/match_izdanie_{1,2,4}_ed5.tsv   — сопоставленные произведения
  compare/only_izdanie_{1,2,4}.tsv         — есть только в раннем издании
  compare/only_izdanie_{1,2,4}_in_ed5.tsv  — есть только в 5-м издании
  compare/otlichiya_izdaniy.md             — сводный отчёт
"""
from __future__ import annotations

import csv
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from edlib import norm_title, title_key, sim  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"


def load_ed5() -> list[dict]:
    works = json.loads((ROOT / "index" / "works.json").read_text(encoding="utf-8"))
    out = []
    for w in works:
        t = w["title"].strip()
        if len(t) < 8:
            continue
        out.append({
            "title": t,
            "volume": w["volume"],
            "page": w.get("page", ""),
            "line": w.get("line", ""),
            "level": w.get("level", ""),
            "key": title_key(t),
            "norm": norm_title(t),
        })
    return out


def load_ed1() -> list[dict]:
    """Систематический указатель 1924 г. + заголовки из томов."""
    out: list[dict] = []
    entries = json.loads((CMP / "index1_entries.json").read_text(encoding="utf-8"))
    located = json.loads((CMP / "ed1_works.json").read_text(encoding="utf-8"))
    loc_by_title = {norm_title(r["title_index"]): r for r in located}
    seen: set[str] = set()
    for e in entries:
        k = title_key(e["title"])
        if not k or k in seen:
            continue
        seen.add(k)
        loc = loc_by_title.get(norm_title(e["title"]))
        out.append({
            "title": e["title"],
            "volume": e["volume"],
            "page": e["page"],
            "key": k,
            "norm": norm_title(e["title"]),
            "printed": (loc or {}).get("title", ""),
            "file": (loc or {}).get("file", ""),
            "line": (loc or {}).get("line", ""),
        })
    return out


def load_ed2() -> list[dict]:
    """Заголовки, распознанные в томах 2-го издания."""
    path = CMP / "works_izdanie_2.tsv"
    out: list[dict] = []
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        for r in reader:
            t = r["название"].strip()
            k = title_key(t)
            if len(k) < 10 or len(t.split()) < 2:
                continue
            out.append({"title": t, "volume": "", "page": "",
                        "file": r.get("файл", ""), "line": r.get("строка", ""),
                        "key": k, "norm": norm_title(t)})
    return out


def load_ed4() -> list[dict]:
    """Алфавитный указатель 4-го издания (ссылки на 4-е и 5-е тома)."""
    path = CMP / "index45_works.json"
    out: list[dict] = []
    if not path.exists():
        return out
    entries = json.loads(path.read_text(encoding="utf-8"))
    for e in entries:
        if not e.get("vol4"):
            continue
        t = e["title"].strip()
        k = title_key(t)
        if len(k) < 10:
            continue
        out.append({"title": t, "volume": e["vol4"], "page": e["p4"],
                    "vol5": e.get("vol5", ""), "p5": e.get("p5", ""),
                    "key": k, "norm": norm_title(t)})
    return out


def match(early: list[dict], ed5: list[dict], fuzzy_cut: float = 0.82):
    """Сопоставляет произведения раннего издания с 5-м."""
    by_key: dict[str, dict] = {}
    for w in ed5:
        by_key.setdefault(w["key"], w)

    # обратный индекс: редкие слова названия -> произведения 5-го издания
    inv: dict[str, list[int]] = {}
    ed5_words: list[set[str]] = []
    for i, w in enumerate(ed5):
        ws = set(x for x in w["norm"].split() if len(x) > 2)
        ed5_words.append(ws)
        for x in ws:
            inv.setdefault(x, []).append(i)

    matched: list[tuple[dict, dict, str]] = []
    unmatched: list[dict] = []
    used5: set[int] = set()
    for e in early:
        hit = by_key.get(e["key"])
        method = "exact"
        if hit is None:
            words_e = [w for w in e["norm"].split() if len(w) > 2]
            if words_e:
                # кандидаты: произведения, содержащие редкое слово названия
                counts: dict[int, int] = {}
                for x in words_e:
                    bucket = inv.get(x)
                    if not bucket or len(bucket) > 4000:
                        continue
                    for i in bucket:
                        counts[i] = counts.get(i, 0) + 1
                best = None
                best_score = 0.0
                for i, c in counts.items():
                    frac = c / len(words_e)
                    if frac < 0.7:
                        continue
                    w = ed5[i]
                    s = max(frac, sim(e["norm"], w["norm"]))
                    if s > best_score:
                        best_score, best = s, w
                if best is not None and best_score >= fuzzy_cut:
                    hit = best
                    method = "fuzzy"
        if hit is None:
            unmatched.append(e)
        else:
            matched.append((e, hit, method))
            used5.add(id(hit))
    return matched, unmatched, used5


def main() -> int:
    ed5 = load_ed5()
    print(f"  5-е издание: {len(ed5)} заголовков")
    sets = {"1": load_ed1(), "2": load_ed2(), "4": load_ed4()}
    for k, v in sets.items():
        print(f"  {k}-е издание: {len(v)} произведений")

    report = ["# Различия в составе изданий ПССЛ\n",
              "Сопоставление перечней произведений ранних изданий с 5-м изданием.",
              "«Только в раннем» — произведения, не найденные в 5-м издании;",
              "«только в 5-м» — произведения, отсутствующие в раннем издании.\n"]

    for key, early in sets.items():
        matched, unmatched, used5 = match(early, ed5)
        exact = sum(1 for _, _, m in matched if m == "exact")
        fuzzy = len(matched) - exact
        # произведения 5-го, не сопоставленные ни с чем
        only5 = [w for w in ed5 if id(w) not in used5]
        with (CMP / f"match_izdanie_{key}_ed5.tsv").open("w", encoding="utf-8") as fh:
            fh.write("издание_раннее\tназвание_раннее\tфайл\tстрока\t"
                     "издание_5\tназвание_5\tтом_5\tстр_5\tсходство\tметод\n")
            for e, w, m in matched:
                score = 1.0 if m == "exact" else round(sim(e["norm"], w["norm"]), 3)
                fh.write(f"{key}-е\t{e['title'][:200]}\t{e.get('file', '')}\t"
                         f"{e.get('line', '')}\t5-е\t{w['title'][:200]}\t"
                         f"{w['volume']}\t{w['page']}\t{score}\t{m}\n")
        with (CMP / f"only_izdanie_{key}.tsv").open("w", encoding="utf-8") as fh:
            fh.write("издание\tназвание\tтом\tстраница\n")
            for e in unmatched:
                fh.write(f"{key}-е\t{e['title'][:200]}\t{e.get('volume', '')}\t"
                         f"{e.get('page', '')}\n")
        with (CMP / f"only_izdanie_{key}_in_ed5.tsv").open("w", encoding="utf-8") as fh:
            fh.write("издание\tназвание\tтом\tстрока\n")
            for w in only5:
                fh.write(f"5-е\t{w['title'][:200]}\t{w['volume']}\t{w['line']}\n")

        print(f"  {key}-е: сопоставлено {len(matched)} (точных {exact}, "
              f"нечётких {fuzzy}), только в раннем {len(unmatched)}, "
              f"только в 5-м {len(only5)}")
        report.append(f"\n## {key}-е издание против 5-го\n")
        report.append(f"- произведений в раннем издании: **{len(early)}**")
        report.append(f"- сопоставлено с 5-м: **{len(matched)}** "
                      f"(точно {exact}, нечётко {fuzzy})")
        report.append(f"- есть только в раннем издании: **{len(unmatched)}**")
        report.append(f"- есть только в 5-м издании: **{len(only5)}**\n")
        if unmatched:
            report.append("### Только в раннем издании (первые 120)\n")
            report.append("| Название | Том | Стр. |")
            report.append("|---|---:|---:|")
            for e in unmatched[:120]:
                report.append(f"| {e['title'][:120]} | {e.get('volume', '')} | "
                              f"{e.get('page', '')} |")
            report.append("")

    (CMP / "otlichiya_izdaniy.md").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"  -> {CMP / 'otlichiya_izdaniy.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
