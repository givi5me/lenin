#!/usr/bin/env python3
"""Раскладка скачанных томов 1-го издания по осмысленным именам.

Читает raw/izdanie_1/<node>/*.txt и кладёт в text/izdanie_1/ под именами
tom_NN[_ch_N].txt / ukazatel_*.txt. Имена томов берутся из заголовка узла
на istmat.org (функции child_nodes/safe_name из fetch_istmat.py).
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
DEST = ROOT / "raw" / "izdanie_1"
TXT = ROOT / "text" / "izdanie_1"

spec = importlib.util.spec_from_file_location("fi", ROOT / "tools" / "fetch_istmat.py")
fi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fi)


def main() -> int:
    TXT.mkdir(parents=True, exist_ok=True)
    nodes = fi.child_nodes()
    n = 0
    for nid, title in nodes:
        d = DEST / nid
        if not d.is_dir():
            continue
        txts = sorted(d.glob("*.txt"))
        if not txts:
            print(f"  пропуск {nid}: нет txt ({title[:50]})")
            continue
        src = txts[0]
        m = fi.VOL_RE.search(title)
        ch = fi.CH_RE.search(title)
        if m:
            name = f"tom_{int(m.group(1)):02d}" + (f"_ch_{ch.group(1)}" if ch else "") + ".txt"
        else:
            slug = re.sub(r"[^а-яa-z0-9]+", "_", title.lower()).strip("_")[:60]
            name = f"ukazatel_{slug}.txt"
        data = src.read_text(encoding="utf-8", errors="replace")
        (TXT / name).write_text(data, encoding="utf-8")
        print(f"  {name:38s} <- node {nid}  ({len(data):,} симв.)")
        n += 1
    print(f"\n  разложено файлов: {n} -> {TXT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
