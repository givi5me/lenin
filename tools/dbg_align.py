#!/usr/bin/env python3
"""Отладка выравнивания: в каком томе раннего издания лежит произведение.

Каждый том загружается ровно один раз — иначе поиск по всем томам
пересобирает индексы и упирается в память и время.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from diff_work import Edition5, EarlyEdition  # noqa: E402
from workalign import Volume, make_anchors  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")

query = sys.argv[1] if len(sys.argv) > 1 else "Задачи нашей партии в интернационале"
keys = sys.argv[2].split(",") if len(sys.argv) > 2 else ["2", "4"]
NPROBE = int(sys.argv[3]) if len(sys.argv) > 3 else 12

ed5 = Edition5()
cands = ed5.find(query)
work = cands[0]
start, end = ed5.body_range(work)
v5 = ed5.volume(work["volume"])
body = [v5.words[i] for i, ln in enumerate(v5.word_line) if start <= ln <= end]
anchors = make_anchors(body, step=200, size=8)
step = max(1, len(anchors) // NPROBE)
probes = [i for i in range(0, len(anchors), step)][:NPROBE]
print(f"работа: {work['title']} | том {work['volume']} строки {start}-{end} "
      f"| слов {len(body)} | якорей {len(anchors)} | зондов {len(probes)}")

for key in keys:
    ed = EarlyEdition(key)
    print(f"\n=== {ed.label} издание, {len(ed.files)} томов")
    hits: dict[str, dict[int, tuple[int, float]]] = {}
    for name in ed._names:
        v = Volume.load(ed.base / name, name)
        found = {}
        for pi in probes:
            pos, a = anchors[pi]
            res = v.locate(a, min_ratio=0.60)
            if res:
                found[pi] = res
        if found:
            hits[name] = found
        del v
    print("  томов с совпадениями:", len(hits))
    for name in ed._names:
        f = hits.get(name, {})
        if not f:
            continue
        avg = sum(r for _, r in f.values()) / len(f)
        print(f"    {name}: зондов {len(f)}/{len(probes)}, среднее качество {avg:.3f}")
        for pi in sorted(f)[:4]:
            i, r = f[pi]
            print(f"        зонд {pi}: поз. {i} качество {r:.3f} :: "
                  f"{' '.join(anchors[pi][1])[:60]}")
    best = max(hits.items(), key=lambda kv: (len(kv[1]),
                                             sum(r for _, r in kv[1].values())), default=None)
    if best:
        print(f"  ЛУЧШИЙ ТОМ: {best[0]} ({len(best[1])}/{len(probes)} зондов)")
