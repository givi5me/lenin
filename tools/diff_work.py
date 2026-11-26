#!/usr/bin/env python3
"""Сопоставление текста одного произведения между изданиями.

Произведение ищется в 5-м издании (по index/works.json), его основной текст
выделяется, а затем разбивается на якоря — короткие отрезки текста через
равные промежутки. Каждый якорь ищется в текстах ранних изданий; последовательность
найденных якорей даёт попарное соответствие фрагментов.

Результат:
  * сходство текста по фрагментам (низкое сходство = редакционная правка);
  * якоря, не найденные в раннем издании (возможные исключения);
  * конкретные расхождения (фрагмент из раннего издания ↔ из 5-го).

Запуск:
    python -I tools/diff_work.py "Государство и революция" --editions 2,4
    python -I tools/diff_work.py --batch compare/batch_works.txt --editions 2,4
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import OrderedDict
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from edlib import norm_title  # noqa: E402
from workalign import (Volume, compare_segments, find_body_start,  # noqa: E402
                       make_anchors)

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
STEP = 200          # шаг между якорями (слов)
ANCHOR_SIZE = 8     # длина якоря (слов)
MIN_MATCH = 0.70    # минимальное качество совпадения якоря (нечёткое)
NPROBE = 12         # число зондов для определения тома

# разделы, заканчивающие основной текст произведения
BODY_END_RE = re.compile(
    r"^\s*(ПРИМЕЧАНИЯ|ПРИМЕЧАНИЕ|ПОСЛЕСЛОВИЕ|ПОДГОТОВИТЕЛЬНЫЕ\s+МАТЕРИАЛЫ|"
    r"ПРИЛОЖЕНИ|УКАЗАТЕЛ|МАТЕРИАЛЫ\s+К|СОДЕРЖАНИЕ\s+КНИГИ)",
    re.IGNORECASE)

# заголовки, которые являются частью одного произведения, а не новым
SUBHEAD_RE = re.compile(
    r"^\s*(ГЛАВА\b|\d+\.\s|ПРИМЕЧАНИЯ|ПОСЛЕСЛОВИЕ|ПРЕДИСЛОВИЕ|ПОДГОТОВИТЕЛЬНЫЕ|"
    r"УКАЗАТЕЛ|ПРИЛОЖЕНИ|МАТЕРИАЛЫ|СОДЕРЖАНИЕ|№|ПРОИЗВЕДЕНИЯ|"
    r"ПИСЬМА\s*$|ПИСЬМО\s+(?:ПЕРВОЕ|ВТОРОЕ|ТРЕТЬЕ|ЧЕТВЕРТОЕ|ПЯТОЕ|ШЕСТОЕ|[IVX]+|\d+)\b)",
    re.IGNORECASE)


# ---------------------------------------------------------------------------
# поиск произведения в 5-м издании
# ---------------------------------------------------------------------------

class LRU:
    """Небольшой кэш томов: держать все тома в памяти нельзя — их 75."""

    def __init__(self, maxsize: int = 3):
        self.maxsize = maxsize
        self.d: OrderedDict = OrderedDict()

    def get(self, key, factory):
        if key in self.d:
            self.d.move_to_end(key)
            return self.d[key]
        v = factory(key)
        self.d[key] = v
        while len(self.d) > self.maxsize:
            self.d.popitem(last=False)
        return v

    def clear(self):
        self.d.clear()


class Edition5:
    label = "5-е"

    def __init__(self):
        self.works = json.loads((ROOT / "index" / "works.json").read_text(encoding="utf-8"))
        self.headings = json.loads(
            (ROOT / "index" / "headings_all.json").read_text(encoding="utf-8"))
        self._vols = LRU(3)

    def volume(self, n: int) -> Volume:
        return self._vols.get(n, lambda k: Volume.load(
            ROOT / "text" / f"tom_{k:02d}.txt", f"5-{k}"))

    def find(self, query: str) -> list[dict]:
        q = norm_title(query)
        qw = [w for w in q.split() if len(w) > 2]
        out = []
        for w in self.works:
            t = norm_title(w["title"])
            tw = set(x for x in t.split() if len(x) > 2)
            common = sum(1 for x in qw if x in tw)
            ratio = SequenceMatcher(None, q, t).ratio()
            score = max(common / max(1, len(qw)), ratio)
            if (qw and common >= max(1, len(qw) - 1)) or ratio >= 0.78:
                out.append({**w, "score": score})
        out.sort(key=lambda x: (-x["score"], x["volume"], x["line"]))
        return out

    def _next_work_line(self, vol: int, work: dict) -> int | None:
        """Строка начала следующего (самостоятельного) произведения в томе."""
        prev = norm_title(work["title"])
        for w in self.works:
            if w["volume"] != vol or int(w["line"]) <= int(work["line"]):
                continue
            if w.get("level") != "h2":
                continue
            t = w["title"]
            if SUBHEAD_RE.match(t) or BODY_END_RE.match(t):
                continue
            cur = norm_title(t)
            if cur and prev and (cur.startswith(prev) or prev.startswith(cur)):
                continue          # подзаголовок того же произведения
            return int(w["line"])
        return None

    def body_range(self, work: dict) -> tuple[int, int]:
        """Границы основного текста произведения (номера строк в txt)."""
        vol = work["volume"]
        hline = int(work["line"])
        # сначала определяем верхнюю границу по следующему заголовку / служебному разделу
        end = None
        for h in self.headings:
            if h["volume"] != vol or h["line"] <= hline:
                continue
            if BODY_END_RE.match(h["title"]):
                end = int(h["line"]) - 1
                break
        nxt = self._next_work_line(vol, work)
        if nxt:
            end = min(end, nxt - 1) if end else nxt - 1
        start = find_body_start(self.volume(vol), hline, max_line=end)
        if not end or end <= start:
            end = start + 3000
        return start, end


# ---------------------------------------------------------------------------
# ранние издания
# ---------------------------------------------------------------------------

class EarlyEdition:
    def __init__(self, key: str):
        self.key = key
        self.label = f"{key}-е"
        self.base = ROOT / "text" / f"izdanie_{key}"
        self.files = sorted(self.base.glob("tom_*.txt"))
        self._vols = LRU(8)
        self._names = [f.name for f in self.files]

    def volume(self, fname: str) -> Volume:
        return self._vols.get(fname, lambda k: Volume.load(self.base / k, k))

    def window(self, home: str | None, span: int = 1) -> list[str] | None:
        """Соседние тома: произведение могло попасть в соседний том."""
        if home is None or home not in self._names:
            return None
        i = self._names.index(home)
        a = max(0, i - span)
        b = min(len(self._names), i + span + 1)
        return self._names[a:b]

    def locate(self, anchor: list[str], after_map: dict[str, int] | None = None,
               min_ratio: float = MIN_MATCH,
               before_map: dict[str, int] | None = None):
        """Ищет якорь в томах издания.

        after_map — словарь «имя файла → минимальная позиция поиска»;
        если None, ищет во всех томах с нуля.
        before_map — необязательный словарь «имя файла → верхняя граница».
        Возвращает (имя файла, индекс слова, качество) или None.
        """
        items = list(after_map.items()) if after_map else \
            [(n, -1) for n in self._names]
        best = None
        for name, aft in items:
            v = self.volume(name)
            bef = before_map.get(name) if before_map else None
            res = v.locate(anchor, min_ratio=min_ratio, after=aft, before=bef)
            if res:
                i, r = res
                if best is None or r > best[2]:
                    best = (name, i, r)
                if r >= 0.995:
                    break
        return best

    def probe_pass(self, works: list[tuple[str, list[tuple[int, list[str]]]]],
                   nprobe: int = NPROBE):
        """Один проход по всем томам: ищет зонды всех работ сразу.

        Так каждый том читается и индексируется ровно один раз на пакет,
        а не по разу на каждое произведение.  Проверка зонда дешёвая:
        ищем только сам факт присутствия якоря (триграмма или половина
        длинных слов) — качество сопоставления считается позже, при
        выравнивании внутри выбранного тома.
        """
        hits: dict[str, dict[str, list]] = {k: {} for k, _ in works}
        probes: dict[str, list] = {}
        for k, anchors in works:
            if not anchors:
                continue
            step = max(1, len(anchors) // max(1, nprobe))
            ps = [anchors[i] for i in range(0, len(anchors), step)][:nprobe]
            probes[k] = ps
        for name in self._names:
            v = self.volume(name)
            for k, ps in probes.items():
                found = []
                for pos, a in ps:
                    if v.probe(a):
                        found.append(pos)
                if found:
                    hits[k][name] = found
        return hits

    def home_volume(self, found: dict[str, list]) -> str | None:
        """Том, где произведение лежит лучше всего."""
        cands = self.home_candidates(found, n=1)
        return cands[0] if cands else None

    def home_candidates(self, found: dict[str, list], n: int = 3) -> list[str]:
        """Несколько томов-кандидатов, отсортированных по числу зондов."""
        def score(item):
            fname, hits = item
            return (len(set(hits)), len(hits))
        return [f for f, _ in sorted(found.items(), key=score, reverse=True)[:n]]


# ---------------------------------------------------------------------------
# сопоставление
# ---------------------------------------------------------------------------

def _seed_home_offset(hv: Volume,
                      anchors: list[tuple[int, list[str]]]) -> tuple[bool, int, int]:
    """Фаза 1: ищет согласованное смещение произведения в домашнем томе.

    Отбрасывает случайные совпадения якорей (например, в оглавлении в конце
    тома) и возвращает (seeded, med_off, start_pos).
    """
    if not anchors:
        return False, 0, -1
    if len(anchors) <= 20:
        probes = list(anchors)
    else:
        idxs = []
        for k in range(16):
            idx = round(k * (len(anchors) - 1) / 15)
            if not idxs or idx != idxs[-1]:
                idxs.append(idx)
        probes = [anchors[idx] for idx in idxs]

    hits: list[tuple[int, int, float]] = []
    for pos5, a in probes:
        res = hv.locate(a, min_ratio=MIN_MATCH, after=-1)
        if res:
            hits.append((pos5, res[0], res[1]))
    if not hits:
        return False, 0, -1

    best_cluster: list[tuple[int, int, float]] = []
    best_key = (-1, -1.0)
    for p0, i0, _ in hits:
        cluster = []
        for p, i, r in hits:
            if p >= p0 and i < i0:
                continue
            if p < p0 and i > i0:
                continue
            if abs((i - i0) - (p - p0)) <= max(2500, int(0.45 * abs(p - p0))):
                cluster.append((p, i, r))
        key = (len(cluster), sum(x[2] for x in cluster))
        if key > best_key:
            best_key = key
            best_cluster = cluster

    if len(best_cluster) >= 2 or (
        len(best_cluster) == 1 and len(anchors) <= 4 and best_cluster[0][2] >= 0.80
    ):
        med_off = int(statistics.median(i - p for p, i, _ in best_cluster))
        start_pos = max(-1, min(i - int(p * 1.3) - 1500 for p, i, _ in best_cluster))
        return True, med_off, start_pos
    return False, 0, -1


def align(ed: EarlyEdition, body_words: list[str],
          anchors: list[tuple[int, list[str]]], home: str | None) -> dict:
    """Выравнивает текст произведения 5-го издания с ранним изданием.

    Сначала по пробным якорям определяется согласованное смещение в «домашнем»
    томе (защита от ложных срабатываний в оглавлении в конце тома), затем
    якоря ищутся последовательно в ограниченном окне вперёд по потоку слов.
    """
    placed = []
    cur_file = home
    seeded, med_off, cur_pos = (
        _seed_home_offset(ed.volume(home), anchors) if home else (False, 0, -1)
    )
    last_pos5 = 0
    placed_any = False

    for pos, a in anchors:
        res = None
        if cur_file and seeded:
            exp = (cur_pos + (pos - last_pos5)) if placed_any else (med_off + pos)
            margin = max(3500, 3 * max(200, pos - last_pos5))
            low = cur_pos if placed_any else max(cur_pos, exp - margin)
            high = exp + margin
            hit = ed.volume(cur_file).locate(a, min_ratio=MIN_MATCH,
                                             after=low, before=high)
            if hit:
                res = (cur_file, hit[0], hit[1])
        elif cur_file:
            res = ed.locate(a, {cur_file: cur_pos + 1})

        if res is None and cur_file:
            if not seeded:
                # запасной поиск по соседним томам, если смещение не закреплено
                win = [f for f in (ed.window(cur_file, span=1) or []) if f != cur_file]
                if win:
                    res = ed.locate(a, {f: -1 for f in win})
            elif cur_pos >= len(ed.volume(cur_file).words) - 6000:
                # произведение дошло до конца тома и могло продолжиться в следующем
                if cur_file in ed._names:
                    idx_f = ed._names.index(cur_file)
                    if idx_f + 1 < len(ed._names):
                        nxt_f = ed._names[idx_f + 1]
                        res = ed.locate(a, {nxt_f: -1},
                                        before_map={nxt_f: 15000})

        if res is None:
            placed.append({"pos5": pos, "anchor": a, "found": False})
            continue
        fname, idx, ratio = res
        if fname != cur_file:
            seeded = False
        cur_file = fname
        cur_pos = idx
        last_pos5 = pos
        placed_any = True
        placed.append({"pos5": pos, "anchor": a, "found": True,
                       "file": fname, "pos": idx, "ratio": round(ratio, 3),
                       "line": ed.volume(fname).line_of_word(idx)})
    # выравнивание по найденным якорям
    found = [p for p in placed if p["found"]]
    segments = []
    for i in range(len(found) - 1):
        p, q = found[i], found[i + 1]
        if p["file"] != q["file"] or q["pos"] <= p["pos"]:
            continue
        v = ed.volume(p["file"])
        a_words = body_words[p["pos5"]:q["pos5"]]
        b_words = v.words[p["pos"]:q["pos"]]
        cmp = compare_segments(a_words, b_words)
        delta5 = q["pos5"] - p["pos5"]
        deltae = q["pos"] - p["pos"]
        line_end = v.line_of_word(q["pos"])
        cmp.update({"pos5": p["pos5"], "line_early": p["line"],
                    "line_early_end": line_end,
                    "file_early": p["file"],
                    "delta_ratio": round(deltae / max(1, delta5), 3),
                    "gap_words": delta5 - deltae,
                    "ocr_gaps": v.empty_runs(p["line"], line_end)})
        segments.append(cmp)
    missing = [p for p in placed if not p["found"]]
    avg = (sum(s["similarity"] for s in segments) / len(segments)) if segments else 0.0
    # суммарный объём сопоставленного текста
    tot5 = sum(s["words_a"] for s in segments)
    tote = sum(s["words_b"] for s in segments)
    return {
        "home_volume": home,
        "anchors_total": len(anchors),
        "anchors_found": len(found),
        "anchors_missing": len(missing),
        "coverage": round(len(found) / max(1, len(anchors)), 4),
        "avg_similarity": round(avg, 4),
        "words_ed5": tot5,
        "words_early": tote,
        "words_ratio": round(tote / max(1, tot5), 4),
        "segments": segments,
        "missing": [{"pos5": m["pos5"], "anchor": " ".join(m["anchor"])} for m in missing],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?", default="")
    ap.add_argument("--editions", default="2,4")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--step", type=int, default=STEP)
    ap.add_argument("--size", type=int, default=ANCHOR_SIZE)
    ap.add_argument("--out", default=str(CMP / "diff_text"))
    ap.add_argument("--batch", default="",
                    help="файл со списком произведений (по одному в строке)")
    args = ap.parse_args()

    queries: list[str] = []
    if args.batch:
        queries = [q.strip() for q in
                   Path(args.batch).read_text(encoding="utf-8").split("\n")
                   if q.strip() and not q.startswith("#")]
    if args.query:
        queries.append(args.query)
    if not queries:
        print("нужен запрос")
        return 1

    ed5 = Edition5()
    eds: dict[str, EarlyEdition] = {}
    for key in [e.strip() for e in args.editions.split(",") if e.strip()]:
        eds[key] = EarlyEdition(key)

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    all_md: list[str] = ["# Сопоставление текстов между изданиями\n"]
    summary_rows: list[str] = []

    # --- 1. подготовка: находим произведения в 5-м издании и строим якоря ---
    prepared: list[dict] = []
    for query in queries:
        print(f"\n{'=' * 60}\n=== {query}")
        cands = ed5.find(query)
        if not cands:
            print("   в 5-м издании не найдено")
            continue
        work = cands[0]
        start, end = ed5.body_range(work)
        v5 = ed5.volume(work["volume"])
        body_words = []
        for i, ln in enumerate(v5.word_line):
            if start <= ln <= end:
                body_words.append(v5.words[i])
        anchors = make_anchors(body_words, step=args.step, size=args.size)
        print(f"   5-е изд.: том {work['volume']} строки {start}—{end}, "
              f"{len(body_words)} слов | {work['title'][:60]}")
        prepared.append({"query": query, "work": work, "start": start, "end": end,
                         "body": body_words, "anchors": anchors})

    # --- 2. один проход по томам каждого раннего издания ---
    homes: dict[str, dict[str, list[str]]] = {k: {} for k in eds}
    for key, ed in eds.items():
        print(f"\n   [поиск томов: {ed.label} издание, {len(ed.files)} томов]")
        hits = ed.probe_pass([(p["query"], p["anchors"]) for p in prepared])
        for p in prepared:
            found = hits.get(p["query"], {})
            cands = ed.home_candidates(found, n=3)
            homes[key][p["query"]] = cands
            detail = ""
            if found:
                detail = ", ".join(
                    f"{f}:{len(v)}" for f, v in sorted(found.items(),
                                                       key=lambda kv: -len(kv[1]))[:3])
            print(f"      {p['query'][:50]:52s} -> {cands[0] if cands else '?'}   {detail}")

    # --- 3. сопоставление ---
    for p in prepared:
        query = p["query"]
        work = p["work"]
        start, end = p["start"], p["end"]
        body_words = p["body"]
        safe = re.sub(r"[^\wа-яё]+", "_", query.lower())[:60].strip("_")
        results = []
        md = [f"# Сопоставление: «{work['title']}»\n",
              f"5-е издание: том {work['volume']}, строки {start}—{end}, "
              f"{len(body_words)} слов\n"]
        for key, ed in eds.items():
            cands = homes[key].get(query) or []
            res = None
            for home in cands[:3]:
                r = align(ed, body_words, p["anchors"], home)
                if res is None or r["coverage"] > res["coverage"]:
                    res = r
                if r["coverage"] >= 0.5:
                    break
            if res is None:
                res = align(ed, body_words, p["anchors"], None)
            res["edition"] = key
            results.append(res)
            print(f"   -- {ed.label}: якорей {res['anchors_found']}/"
                  f"{res['anchors_total']} ({res['coverage']:.0%}), "
                  f"сходство {res['avg_similarity']}, "
                  f"объём {res['words_ratio']:.0%}")
            summary_rows.append(
                f"| {work['title'][:60]} | {work['volume']} | {ed.label} | "
                f"{res['coverage']:.0%} | {res['avg_similarity']} | "
                f"{res['words_ratio']:.0%} |")
            md.append(f"\n## {ed.label} издание\n")
            md.append(f"- том в раннем издании: {res['home_volume']}")
            md.append(f"- якорей: {res['anchors_found']} из {res['anchors_total']} "
                      f"({res['coverage']:.0%}); не найдено: {res['anchors_missing']}")
            md.append(f"- среднее сходство фрагментов: {res['avg_similarity']}")
            md.append(f"- объём сопоставленного текста: {res['words_early']} слов "
                      f"против {res['words_ed5']} в 5-м издании "
                      f"({res['words_ratio']:.0%})\n")

            # --- фрагменты с заметным расхождением объёма ---
            gaps = [s for s in res["segments"] if abs(s["gap_words"]) >= 40]
            md.append(f"\n### Фрагменты с расхождением объёма (≥40 слов): "
                      f"{len(gaps)}\n")
            md.append("| Поз. в 5-м | Файл / стр. раннего | Слов (5-е / раннее) | "
                      "Отношение | Разница | Пропуски OCR |")
            md.append("|---:|---|---:|---:|---:|---:|")
            for s in gaps[:60]:
                md.append(f"| {s['pos5']} | {s['file_early']} / {s['line_early']} | "
                          f"{s['words_a']} / {s['words_b']} | {s['delta_ratio']} | "
                          f"{s['gap_words']:+d} | {s['ocr_gaps']} |")
            md.append("\n*«Пропуски OCR» — места с двумя и более пустыми строками "
                      "подряд в раннем издании; в таких местах не хватает текста "
                      "из-за распознавания, а не из-за правки.*\n")

            # --- фрагменты с наименьшим сходством ---
            low = sorted(res["segments"], key=lambda s: s["similarity"])[:25]
            md.append("\n### Фрагменты с наименьшим сходством\n")
            for s in low:
                md.append(f"\n**5-е изд., поз. {s['pos5']}** (раннее: "
                          f"{s['file_early']} стр.{s['line_early']}) — сходство "
                          f"{s['similarity']}, слов {s['words_a']}/{s['words_b']}, "
                          f"пропусков OCR: {s['ocr_gaps']}\n")
                for d in s["diffs"][:8]:
                    if d["a"] and d["b"]:
                        md.append(f"- контекст (раннее): …{d['b_ctx']} "
                                  f"⟨**{d['b'][:250]}**⟩ {d['b_after']}…")
                        md.append(f"- контекст (5-е): …{d['a_ctx']} "
                                  f"⟨**{d['a'][:250]}**⟩ {d['a_after']}…")
                    elif d["a"]:
                        md.append(f"- есть только в 5-м: …{d['a_ctx']} "
                                  f"⟨**{d['a'][:250]}**⟩…")
                    else:
                        md.append(f"- есть только в раннем: …{d['b_ctx']} "
                                  f"⟨**{d['b'][:250]}**⟩…")
            if res["missing"]:
                md.append(f"\n### Не найденные якоря ({res['anchors_missing']})\n")
                md.append("*(отсутствие якоря может означать как исключение "
                          "текста, так и ошибку OCR)*\n")
                for m in res["missing"][:80]:
                    md.append(f"- поз. {m['pos5']}: …{m['anchor']}…")
            md.append("")

        (outdir / f"{safe}.json").write_text(
            json.dumps({"work": work, "body": {"start": start, "end": end,
                                               "words": len(body_words)},
                        "results": results}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        (outdir / f"{safe}.md").write_text("\n".join(md), encoding="utf-8")
        print(f"   -> {outdir / (safe + '.md')}")
        all_md.append("\n" + "\n".join(md))

    if summary_rows:
        all_md.insert(1, "\n## Сводка\n\n| Произведение | Том 5-го | Издание | "
                        "Покрытие | Сходство | Объём |\n|---|---:|---|---:|---:|---:|")
        all_md.insert(2, "\n".join(summary_rows))
        (outdir / "_svodka.md").write_text("\n".join(all_md), encoding="utf-8")
        print(f"\n  -> {outdir / '_svodka.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
