#!/usr/bin/env python3
"""Перечисление и скачивание ранних изданий сочинений Ленина с archive.org.

archive.org отдаёт для каждой книги:
  <id>_djvu.txt — OCR-текст (готовый, без PDF-разбора)
  <id>.pdf      — скан

Скрипт умеет:
  list   — показать все найденные позиции (идентификатор, том, год, файлы)
  fetch  — скачать выбранные тома (txt и/или pdf)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
EARLY = ROOT / "raw" / "rannie_izdaniya"
UA = "Mozilla/5.0 (X11; Linux x86_64) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA}

SEARCH_QUERIES = [
    'title:("Сочинения") AND creator:("Ленин")',
    'title:("Собрание сочинений") AND creator:("Ленин")',
    'identifier:(leninvisochinenijav30tomahizd2e*)',
    'identifier:(sochinenijat*)',
    'title:("Ленин") AND title:("Изд. 3")',
    'title:("Ленин") AND title:("издание третье")',
    'title:("Сочинения") AND title:("изд. 1")',
]

VOL_RE = re.compile(r"[Тт]\.?\s*(\d{1,2})\s*[:.]?\s*", re.U)


def api_search(query: str, rows: int = 200, page: int = 1) -> list[dict]:
    params = [("q", query), ("fl[]", "identifier"), ("fl[]", "title"),
              ("fl[]", "date"), ("fl[]", "creator"), ("rows", str(rows)),
              ("page", str(page)), ("output", "json")]
    for attempt in range(3):
        try:
            r = requests.get("https://archive.org/advancedsearch.php",
                             params=params, headers=HEADERS, timeout=60)
            r.raise_for_status()
            return r.json().get("response", {}).get("docs", [])
        except Exception:
            time.sleep(2 ** attempt)
    return []


def item_meta(identifier: str) -> dict:
    for attempt in range(3):
        try:
            r = requests.get(f"https://archive.org/metadata/{identifier}",
                             headers=HEADERS, timeout=60)
            r.raise_for_status()
            return r.json()
        except Exception:
            time.sleep(2 ** attempt)
    return {}


def vol_number(title: str) -> int | None:
    m = VOL_RE.search(title or "")
    if not m:
        return None
    n = int(m.group(1))
    return n if 1 <= n <= 60 else None


def collect() -> list[dict]:
    seen: dict[str, dict] = {}
    for q in SEARCH_QUERIES:
        docs = api_search(q)
        print(f"  запрос {q!r}: {len(docs)}", flush=True)
        for d in docs:
            ident = d.get("identifier")
            if not ident:
                continue
            title = str(d.get("title") or "")
            if ident not in seen:
                seen[ident] = {
                    "identifier": ident,
                    "title": title,
                    "date": str(d.get("date") or ""),
                    "volume": vol_number(title),
                    "files": {},
                }
    # уточняем файлы
    out = []
    for ident, rec in seen.items():
        meta = item_meta(ident)
        files = {}
        for f in (meta.get("files") or []):
            n = f.get("name", "")
            if n.lower().endswith((".pdf", "_djvu.txt")):
                files[n] = int(f.get("size") or 0)
        rec["files"] = files
        rec.setdefault("description", "")
        out.append(rec)
        time.sleep(0.15)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["list", "fetch"])
    ap.add_argument("--prefix", default="", help="фильтр по префиксу идентификатора")
    ap.add_argument("--kind", default="txt,pdf", help="что качать: txt,pdf")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    cache = ROOT / "raw" / "archive_org_items.json"
    if cache.exists():
        items = json.loads(cache.read_text(encoding="utf-8"))
    else:
        print("== Перечисление позиций archive.org ==", flush=True)
        items = collect()
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  позиций: {len(items)}")

    sel = [it for it in items if it["identifier"].startswith(args.prefix)]
    sel = [it for it in sel if it["files"]]
    sel.sort(key=lambda it: (it.get("volume") or 99, it["identifier"]))

    if args.action == "list":
        for it in sel:
            v = it.get("volume")
            sizes = ", ".join(f"{n.split('.')[-1][:9]}:{s:,}" for n, s in it["files"].items())
            print(f"  т.{str(v or '?'):>3} {it['date'][:4]} {it['identifier'][:52]:52s} | {it['title'][:58]}")
            print(f"        {sizes}")
        return 0

    # скачивание
    kinds = [k.strip() for k in args.kind.split(",") if k.strip()]
    jobs = []
    for it in sel:
        base = EARLY / it["identifier"]
        base.mkdir(parents=True, exist_ok=True)
        for name, size in it["files"].items():
            if name.endswith("_djvu.txt") and "txt" in kinds:
                jobs.append((it, name, base / f"{it['identifier']}.txt"))
            elif name.endswith(".pdf") and "pdf" in kinds:
                jobs.append((it, name, base / f"{it['identifier']}.pdf"))
    print(f"== Скачивание {len(jobs)} файлов ==", flush=True)

    def do(job):
        it, name, dest = job
        url = f"https://archive.org/download/{it['identifier']}/{name}"
        if dest.exists() and dest.stat().st_size > 1024:
            return f"cached {dest.name} ({dest.stat().st_size:,} B)"
        for attempt in range(3):
            try:
                with requests.get(url, headers=HEADERS, stream=True, timeout=180) as r:
                    r.raise_for_status()
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    with tmp.open("wb") as fh:
                        for chunk in r.iter_content(1 << 18):
                            if chunk:
                                fh.write(chunk)
                    tmp.replace(dest)
                return f"ok {dest.name} ({dest.stat().st_size:,} B)"
            except Exception as exc:
                if attempt == 2:
                    return f"ERR {dest.name}: {type(exc).__name__}"
                time.sleep(2 ** attempt)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for res in pool.map(do, jobs):
            print(f"  [{res}]", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
