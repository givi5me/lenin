#!/usr/bin/env python3
"""Сборка единого текстового корпуса ПССЛ (5-е издание).

Скрипт делает две вещи:

1. `--merged`  — сливает электронную расшифровку (uaio.ru, 55 томов) в один
   файл `text/VSE_V_ODINOM_FAYLE.txt` с разделителями томов.  Это основной
   рабочий корпус для дальнейшей обработки.

2. `--scans`   — чистит OCR печатных сканов 5-го издания (archive.org,
   item `lenin-pss-5`) и складывает их в `text/izdanie_5_pss/`:
   склеивает переносы по слогам, убирает колонтитулы и номера страниц.
   Это независимый «печатный» контрольный корпус.

Результаты:
  text/VSE_V_ODINOM_FAYLE.txt   — весь 5-й том ПССЛ одним файлом
  text/VSE_IZ_SKANOV.txt         — то же по печатным сканам
  text/izdanie_5_pss/tom_NN.txt  — очищенный текст каждого тома
  text/izdanie_5_pss/soderzhanie.txt, ukazateli.txt
"""
from __future__ import annotations

import argparse
import glob
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
TEXT = ROOT / "text"
SCAN = ROOT / "raw" / "pss5_ocr"
OUT_SCAN = TEXT / "izdanie_5_pss"

BAR = "=" * 78

# колонтитулы и номера страниц печатного тома
HEAD_RE = re.compile(
    r"^\s*(?:"
    r"\d{1,4}\s*В\.\s*И\.\s*ЛЕНИН(?:А)?(?:\s*\d{1,4})?|"
    r"В\.\s*И\.\s*ЛЕНИН(?:А)?\s*\d{1,4}|"
    r"ПРЕДИСЛОВИЕ\s+[IVXLC]{1,6}|"
    r"СОДЕРЖАНИЕ\s+[IVXLC]{1,6}"
    r")\s*$",
    re.IGNORECASE)
PAGE_NUM_RE = re.compile(r"^\s*\d{1,4}\s*$")
# перенос по слогам: буква — перенос — буква
HYPH_RE = re.compile(r"(?<=[А-Яа-яЁёA-Za-z])[-‐‑]\s*\n\s*(?=[А-Яа-яЁёA-Za-z])")


def clean_scan(text: str, drop_running_heads: bool = True) -> str:
    """Чистка OCR скана: склейка переносов, чистка колонтитулов, пустых серий."""
    text = text.replace("­", "")
    text = HYPH_RE.sub("", text)
    out: list[str] = []
    blanks = 0
    for line in text.split("\n"):
        line = line.rstrip()
        if not line.strip():
            blanks += 1
            if blanks <= 2:
                out.append("")
            continue
        blanks = 0
        if drop_running_heads and (HEAD_RE.match(line) or PAGE_NUM_RE.match(line)):
            continue
        out.append(line)
    return "\n".join(out).strip() + "\n"


def volume_title(path: Path, num: int) -> str:
    """Подзаголовок тома с титульной страницы скана.

    Номер тома на титуле распознан часто неверно («б» вместо «6»,
    «29» вместо «25»), поэтому берём не номер, а текст между словом
    «ТОМ» и началом издательских строк.
    """
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except OSError:
        return ""
    lines = [ln.strip() for ln in head.split("\n")]
    idx = [i for i, ln in enumerate(lines) if re.fullmatch(r"ТОМ", ln, re.IGNORECASE)]
    if not idx:
        return ""
    i = idx[-1]
    tail: list[str] = []
    for ln in lines[i + 1:]:
        if re.match(r"^(ИЗДАТЕЛЬСТВО|Государственное издательство|"
                    r"ГОСУДАРСТВЕННОЕ\s+ИЗДАТЕЛЬСТВО)", ln, re.IGNORECASE):
            break
        if ln:
            tail.append(ln)
    # убрать мусор: отдельные номера, знаки, год издания издательства
    keep = [ln for ln in tail
            if not re.fullmatch(r"[\d\W]{0,4}", ln)
            and not re.fullmatch(r"[А-Яа-яЁёA-Za-z]{1,3}", ln)
            and not re.fullmatch(r"(19|20)\d{2}", ln)]
    title = re.sub(r"\s+", " ", " ".join(keep)).strip(" .~—")
    return title if 2 < len(title) < 120 else ""


def build_scans() -> int:
    OUT_SCAN.mkdir(parents=True, exist_ok=True)
    titles: dict[int, str] = {}
    for d in sorted(SCAN.glob("[0-9][0-9]")):
        num = int(d.name)
        files = sorted(d.glob("*.txt"))
        if not files:
            continue
        titles[num] = volume_title(files[0], num)
        text = clean_scan(files[0].read_text(encoding="utf-8", errors="replace"))
        dest = OUT_SCAN / f"tom_{num:02d}.txt"
        dest.write_text(text, encoding="utf-8")
        print(f"  том {num:02d}: {len(text):>9,} симв.  {titles[num][:50]}")

    for src_name, dest_name in (("soderzhanie/soderzhanie_djvu.txt", "soderzhanie.txt"),
                                ("idx/ukazateli_djvu.txt", "ukazateli.txt")):
        src = SCAN / src_name
        if src.exists():
            text = clean_scan(src.read_text(encoding="utf-8", errors="replace"))
            (OUT_SCAN / dest_name).write_text(text, encoding="utf-8")
            print(f"  {dest_name}: {len(text):,} симв.")

    (OUT_SCAN / "TOMAH_TITLES.tsv").write_text(
        "том\tподзаголовок\n" + "\n".join(f"{k}\t{v}" for k, v in sorted(titles.items())) + "\n",
        encoding="utf-8")
    return 0


def merge_vols(out_path: Path, vol_dir: Path, pattern: str, titles: dict[int, str],
               header: str) -> None:
    vols = sorted(vol_dir.glob(pattern))
    with out_path.open("w", encoding="utf-8") as fh:
        for p in vols:
            m = re.search(r"(\d{1,2})", p.stem)
            num = int(m.group(1)) if m else 0
            title = titles.get(num, "")
            fh.write(f"\n{BAR}\n")
            fh.write(f"{header.format(num=num, title=title)}\n")
            fh.write(f"{BAR}\n\n")
            fh.write(p.read_text(encoding="utf-8", errors="replace"))
            fh.write("\n")
    print(f"  -> {out_path}  ({out_path.stat().st_size / 1048576:.1f} МБ)")


def build_merged() -> int:
    titles: dict[int, str] = {}
    tsv = OUT_SCAN / "TOMAH_TITLES.tsv"
    if tsv.exists():
        for line in tsv.read_text(encoding="utf-8").splitlines()[1:]:
            if "\t" in line:
                n, t = line.split("\t", 1)
                if n.strip().isdigit():
                    titles[int(n)] = t.strip()
    print("  5-е издание (электронная расшифровка):")
    merge_vols(TEXT / "VSE_V_ODINOM_FAYLE.txt", TEXT, "tom_*.txt", titles,
               "ТОМ {num:02d}. {title}")

    scans = sorted(OUT_SCAN.glob("tom_*.txt"))
    if scans:
        print("  5-е издание (печатные сканы):")
        merge_vols(TEXT / "VSE_IZ_SKANOV.txt", OUT_SCAN, "tom_*.txt", titles,
                   "ТОМ {num:02d}. {title}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--merged", action="store_true", help="собрать единый файл")
    ap.add_argument("--scans", action="store_true", help="очистить сканы")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    if args.all or args.scans:
        build_scans()
    if args.all or args.merged:
        build_merged()
    return 0


if __name__ == "__main__":
    sys.exit(main())
