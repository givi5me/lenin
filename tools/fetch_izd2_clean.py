#!/usr/bin/env python3
"""Скачивание 2-го издания сочинений Ленина с archive.org (комплект sochinenijat*).

В archive.org есть два набора одних и тех же томов:
  * leninvisochinenijav30tomahizd2e* — метаданные перепутаны (4 тома — дубликаты
    с чужими номерами, реально отсутствуют тома 6, 11, 13, 18);
  * sochinenijat* — та же серия, но с корректной нумерацией томов.

Этот скрипт берёт sochinenijat* (30 томов, 1929-1935) и раскладывает:
  raw/izdanie_2_clean/<ident>/<ident>_djvu.txt + .pdf
  raw/izdanie_2_pdf/tom_NN.pdf
  text/izdanie_2/tom_NN.txt
"""
from __future__ import annotations

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
DEST = ROOT / "raw" / "izdanie_2_clean"
PDFDIR = ROOT / "raw" / "izdanie_2_pdf"
TXT = ROOT / "text" / "izdanie_2"
UA = "Mozilla/5.0 (X11; Linux x86_64) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA}

VOL_RE = re.compile(r"^sochinenijat(\d{1,2})", re.IGNORECASE)
# заголовок позиции вида «Сочинения. Т. 11. 1907» — только такие относятся к изданию
TITLE_RE = re.compile(r"^\s*Сочинения\s*\.\s*Т\.\s*(\d{1,2})\b", re.IGNORECASE)


def search_items() -> list[tuple[int, str]]:
    """[(номер тома, identifier)] для комплекта сочинений.

    Проверка по карточке позиции: у сборников Ленина в description стоит
    «Ленин, Владимир Ильич (1870-1924). Сочинения / В. И. Ленин. - Издание 2-е,
    исправленное и дополненное», а в creator — «Ленин Владимир Ильич».
    У чужих книг (Пушкин, Карамзин, Зиновьев) этого нет, хотя заголовок
    архива у них тоже «Сочинения. Т. N».
    """
    params = [("q", "identifier:sochinenijat*"), ("fl[]", "identifier"),
              ("fl[]", "title"), ("rows", "200"), ("output", "json")]
    cands: list[tuple[int, str]] = []
    for attempt in range(3):
        try:
            r = requests.get("https://archive.org/advancedsearch.php",
                             params=params, headers=HEADERS, timeout=60)
            r.raise_for_status()
            for d in r.json().get("response", {}).get("docs", []):
                ident = d.get("identifier", "")
                title = str(d.get("title") or "")
                m = TITLE_RE.match(title)
                if m:
                    cands.append((int(m.group(1)), ident))
            break
        except Exception:
            time.sleep(2 ** attempt)

    out: dict[int, str] = {}
    for vol, ident in cands:
        meta = item_meta(ident)
        desc = str(meta.get("description") or "")
        creators = meta.get("creator") or []
        if isinstance(creators, str):
            creators = [creators]
        creator_txt = " ".join(str(c) for c in creators)
        is_lenin = ("Ленин" in creator_txt) or desc.strip().startswith("Ленин")
        if not is_lenin:
            print(f"  пропуск (не Ленин): {ident} — {meta.get('title')}", flush=True)
            continue
        out.setdefault(vol, ident)
        time.sleep(0.2)
    return sorted((v, i) for v, i in out.items())


def item_meta(ident: str) -> dict:
    for attempt in range(3):
        try:
            r = requests.get(f"https://archive.org/metadata/{ident}",
                             headers=HEADERS, timeout=60)
            r.raise_for_status()
            return r.json().get("metadata", {})
        except Exception:
            time.sleep(2 ** attempt)
    return {}


def files_of(ident: str) -> dict[str, str]:
    for attempt in range(3):
        try:
            r = requests.get(f"https://archive.org/metadata/{ident}",
                             headers=HEADERS, timeout=60)
            r.raise_for_status()
            out = {}
            for f in r.json().get("files", []):
                n = f.get("name", "")
                if n.endswith("_djvu.txt"):
                    out["txt"] = n
                elif n.lower().endswith(".pdf"):
                    out["pdf"] = n
            return out
        except Exception:
            time.sleep(2 ** attempt)
    return {}


def download(ident: str, name: str, dest: Path) -> str:
    if dest.exists() and dest.stat().st_size > 1024:
        return f"cached {dest.name} ({dest.stat().st_size:,} B)"
    url = f"https://archive.org/download/{ident}/{name}"
    for attempt in range(4):
        try:
            with requests.get(url, headers=HEADERS, stream=True, timeout=300) as r:
                r.raise_for_status()
                tmp = dest.with_suffix(dest.suffix + ".part")
                with tmp.open("wb") as fh:
                    for chunk in r.iter_content(1 << 18):
                        if chunk:
                            fh.write(chunk)
                tmp.replace(dest)
            return f"ok {dest.name} ({dest.stat().st_size:,} B)"
        except Exception as exc:
            if attempt == 3:
                return f"ERR {dest.name}: {type(exc).__name__}"
            time.sleep(3 * (attempt + 1))


def handle(vol: int, ident: str) -> str:
    d = DEST / ident
    d.mkdir(parents=True, exist_ok=True)
    fs = files_of(ident)
    if "txt" not in fs:
        return f"ERR т.{vol} {ident}: нет djvu.txt"
    r_txt = download(ident, fs["txt"], d / f"{ident}.txt")
    PDFDIR.mkdir(parents=True, exist_ok=True)
    r_pdf = ("—")
    if "pdf" in fs:
        r_pdf = download(ident, fs["pdf"], PDFDIR / f"tom_{vol:02d}.pdf")
    # раскладываем текст
    src = d / f"{ident}.txt"
    if src.exists():
        TXT.mkdir(parents=True, exist_ok=True)
        data = src.read_text(encoding="utf-8", errors="replace")
        (TXT / f"tom_{vol:02d}.txt").write_text(data, encoding="utf-8")
    return f"т.{vol:02d} {ident} | {r_txt} | {r_pdf}"


def main() -> int:
    items = search_items()
    print(f"== 2-е издание (sochinenijat*): найдено томов {len(items)} ==", flush=True)
    for v, i in items:
        print(f"   т.{v:02d}  {i}")
    missing = [v for v in range(1, 31) if v not in {x for x, _ in items}]
    if missing:
        print(f"  !! нет позиций для томов: {missing}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(handle, v, i) for v, i in items]
        for fut in as_completed(futs):
            print(f"  [{fut.result()}]", flush=True)
    print(f"\n  файлов в text/izdanie_2: {len(list(TXT.glob('tom_*.txt')))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
