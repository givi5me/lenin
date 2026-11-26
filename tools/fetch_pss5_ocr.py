#!/usr/bin/env python3
"""Скачивание OCR-текста 5-го издания ПССЛ с archive.org (item lenin-pss-5).

В источнике лежат сканы печатных томов (55 томов + том указателей + файл
«СОДЕРЖАНИЕ») и их OCR-раскладки `_djvu.txt`.  OCR-текст сохраняет порядок
чтения, в отличие от pdftotext, который в двухколоночной вёрстке переставляет
строки.

Схема раскладки:
    raw/pss5_ocr/<NN>/<файл>.txt   — том N (двузначный номер)
    raw/pss5_ocr/idx/...           — том алфавитного/предметного указателей
    raw/pss5_ocr/soderzhanie/...   — печатное «СОДЕРЖАНИЕ» всего издания
    raw/chrono/...                 — Хронологический указатель произведений (1959)

Запуск:
    /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pss5_ocr.py --txt
    /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pss5_ocr.py --pdf
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
RAW = ROOT / "raw"
BASE = "https://archive.org/download"
HEADERS = {"User-Agent": "Mozilla/5.0 (research; text extraction)"}

ITEM = "lenin-pss-5"
CHRONO = "khronologicheskiy_ukazatel_proizvedeniy_lenina"


def metadata(ident: str) -> dict:
    for attempt in range(5):
        try:
            r = requests.get(f"https://archive.org/metadata/{ident}",
                             headers=HEADERS, timeout=120)
            r.raise_for_status()
            return r.json()
        except Exception as exc:  # noqa: BLE001
            print(f"  metadata {ident}: попытка {attempt + 1}: {exc}", flush=True)
            time.sleep(5 * (attempt + 1))
    raise SystemExit(f"не удалось получить метаданные {ident}")


def download(url: str, dest: Path, *, tries: int = 5) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"  уже есть: {dest.name} ({dest.stat().st_size:,} B)", flush=True)
        return True
    for attempt in range(tries):
        try:
            with requests.get(url, headers=HEADERS, timeout=300, stream=True) as r:
                r.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".part")
                with tmp.open("wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        if chunk:
                            fh.write(chunk)
                tmp.rename(dest)
            print(f"  ok {dest.name} ({dest.stat().st_size:,} B)", flush=True)
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"  попытка {attempt + 1}: {exc}", flush=True)
            time.sleep(4 * (attempt + 1))
    return False


VOL_RE = re.compile(r"Том\s+(\d{2})\.")


def plan_from_meta(meta: dict) -> list[tuple[str, Path]]:
    """[(имя файла в архиве, путь назначения)] для OCR-текстов."""
    plan: list[tuple[str, Path]] = []
    for f in meta.get("files", []):
        name = f.get("name", "")
        if not name.endswith("_djvu.txt"):
            continue
        if "СОДЕРЖАНИЕ" in name:
            plan.append((name, RAW / "pss5_ocr" / "soderzhanie" / "soderzhanie_djvu.txt"))
            continue
        if "указатель" in name:
            plan.append((name, RAW / "pss5_ocr" / "idx" / "ukazateli_djvu.txt"))
            continue
        m = VOL_RE.search(name)
        if m:
            vol = int(m.group(1))
            safe = re.sub(r"[^0-9A-Za-zА-Яа-яЁё .()\-]", "_", name)[:120]
            plan.append((name, RAW / "pss5_ocr" / f"{vol:02d}" / safe))
    return plan


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--txt", action="store_true", help="скачать OCR-тексты")
    ap.add_argument("--pdf", action="store_true", help="скачать PDF-сканы")
    ap.add_argument("--chrono", action="store_true", help="скачать хронологический указатель")
    ap.add_argument("--item", default=ITEM)
    args = ap.parse_args()
    if not (args.txt or args.pdf or args.chrono):
        args.txt = True

    manifest: list[dict] = []

    if args.txt or args.pdf:
        print(f"== archive.org: {args.item} ==", flush=True)
        meta = metadata(args.item)
        for name, dest in plan_from_meta(meta):
            if args.txt:
                url = f"{BASE}/{args.item}/{requests.utils.quote(name)}"
                if download(url, dest):
                    manifest.append({"item": args.item, "file": name,
                                     "path": str(dest.relative_to(ROOT)),
                                     "size": dest.stat().st_size})
        if args.pdf:
            for f in meta.get("files", []):
                name = f.get("name", "")
                if not name.endswith(".pdf"):
                    continue
                if "СОДЕРЖАНИЕ" in name:
                    dest = RAW / "pss5_ocr" / "soderzhanie" / "soderzhanie.pdf"
                elif "указатель" in name:
                    dest = RAW / "pss5_ocr" / "idx" / "ukazateli.pdf"
                else:
                    m = VOL_RE.search(name)
                    if not m:
                        continue
                    vol = int(m.group(1))
                    safe = re.sub(r"[^0-9A-Za-zА-Яа-яЁё .()\-]", "_", name)[:120]
                    dest = RAW / "pss5_ocr" / f"{vol:02d}" / safe
                url = f"{BASE}/{args.item}/{requests.utils.quote(name)}"
                if download(url, dest):
                    manifest.append({"item": args.item, "file": name,
                                     "path": str(dest.relative_to(ROOT)),
                                     "size": dest.stat().st_size})

    if args.chrono:
        print(f"== archive.org: {CHRONO} ==", flush=True)
        meta = metadata(CHRONO)
        for f in meta.get("files", []):
            name = f.get("name", "")
            if name.endswith("_djvu.txt"):
                dest = RAW / "chrono" / "khronologicheskiy_ukazatel_djvu.txt"
                url = f"{BASE}/{CHRONO}/{requests.utils.quote(name)}"
                if download(url, dest):
                    manifest.append({"item": CHRONO, "file": name,
                                     "path": str(dest.relative_to(ROOT)),
                                     "size": dest.stat().st_size})
            elif name.endswith(".pdf"):
                dest = RAW / "chrono" / "khronologicheskiy_ukazatel.pdf"
                url = f"{BASE}/{CHRONO}/{requests.utils.quote(name)}"
                if download(url, dest):
                    manifest.append({"item": CHRONO, "file": name,
                                     "path": str(dest.relative_to(ROOT)),
                                     "size": dest.stat().st_size})

    out = RAW / "pss5_manifest.json"
    old = []
    if out.exists():
        try:
            old = json.loads(out.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old = []
    seen = {r.get("path") for r in old}
    for r in manifest:
        if r["path"] not in seen:
            old.append(r)
            seen.add(r["path"])
    out.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n  файлов в манифесте: {len(old)} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
