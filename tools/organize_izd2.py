#!/usr/bin/env python3
"""Раскладка скачанных томов 2-го издания по осмысленным именам.

archive.org отдаёт OCR-текст (`_djvu.txt`) и скан (pdf) для каждой позиции.
Номер тома берётся из кэша raw/archive_org_items.json (поле volume).

Результат: text/izdanie_2/tom_NN.txt (+ pdf в raw/rannie_izdaniya/... уже есть).
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
EARLY = ROOT / "raw" / "rannie_izdaniya"
TXT = ROOT / "text" / "izdanie_2"
PDF = ROOT / "raw" / "izdanie_2_pdf"


def main() -> int:
    items = json.loads((ROOT / "raw" / "archive_org_items.json").read_text(encoding="utf-8"))
    vol_of = {}
    for it in items:
        ident = it["identifier"]
        if ident.startswith("leninvisochinenijav30tomahizd2e") and it.get("volume"):
            vol_of[ident] = int(it["volume"])

    TXT.mkdir(parents=True, exist_ok=True)
    PDF.mkdir(parents=True, exist_ok=True)
    done = []
    for ident, vol in sorted(vol_of.items(), key=lambda kv: kv[1]):
        src_dir = EARLY / ident
        if not src_dir.is_dir():
            continue
        txt_src = src_dir / f"{ident}.txt"
        pdf_src = src_dir / f"{ident}.pdf"
        out_txt = TXT / f"tom_{vol:02d}.txt"
        out_pdf = PDF / f"tom_{vol:02d}.pdf"
        if txt_src.exists():
            shutil.copyfile(txt_src, out_txt)
        if pdf_src.exists():
            shutil.copyfile(pdf_src, out_pdf)
        done.append(vol)
        print(f"  том {vol:02d} <- {ident} "
              f"(txt {out_txt.stat().st_size:,} B)" if out_txt.exists() else f"  том {vol:02d}: нет txt")
    print(f"\n  готово томов: {len(done)} -> {TXT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
