#!/usr/bin/env python3
"""Докачка недостающих томов 1-го издания с istmat.org (мягкий темп).

istmat отдаёт 429 при частых запросах, поэтому здесь: одна сессия с keep-alive,
пауза между запросами, долгий откат при 429 и обход по кругу, пока
не скачаются все тома.
"""
from __future__ import annotations

import importlib.util
import random
import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
DEST = ROOT / "raw" / "izdanie_1"

spec = importlib.util.spec_from_file_location("fi", ROOT / "tools" / "fetch_istmat.py")
fi = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fi)


def pick(nodes):
    """Возвращает список (node, title, pdf_url) для ещё не скачанных томов."""
    out = []
    for nid, title in nodes:
        d = DEST / nid
        if d.is_dir() and any(f.name.endswith(".pdf") for f in d.iterdir()):
            continue
        files = fi.files_of(nid)
        pdfs = [f for f in files if f.lower().endswith(".pdf")]
        if not pdfs:
            out.append((nid, title, None))
        else:
            out.append((nid, title, pdfs[0]))
    return out


def main() -> int:
    sess = requests.Session()
    sess.headers.update(fi.HEADERS)
    sess.headers["Accept"] = "application/pdf,*/*"
    sess.headers["Accept-Language"] = "ru-RU,ru;q=0.9"
    sess.headers["Referer"] = "https://istmat.org/"

    nodes = fi.child_nodes()
    todo = pick(nodes)
    print(f"== 1-е изд.: осталось {len(todo)} томов ==", flush=True)
    for nid, title, url in todo:
        print(f"   /node/{nid}  {title[:70]}  {url}", flush=True)
    if not todo:
        return 0

    rnd = random.Random(7)
    for rnd_no in range(1, 6):
        remaining = []
        for nid, title, url in todo:
            if url is None:
                print(f"  !! {nid}: нет pdf, пропуск", flush=True)
                continue
            d = DEST / nid
            d.mkdir(parents=True, exist_ok=True)
            local = d / fi.safe_name(title, nid, url)
            if local.exists() and local.stat().st_size > 100_000:
                print(f"  cached {local.name}", flush=True)
                continue
            ok = False
            for attempt in range(6):
                try:
                    with sess.get(url, stream=True, timeout=600) as r:
                        if r.status_code != 200:
                            wait = 180 + attempt * 120 + rnd.randint(0, 60)
                            print(f"  429/err {r.status_code} {nid} -> ждём {wait} c",
                                  flush=True)
                            time.sleep(wait)
                            continue
                        tmp = local.with_suffix(local.suffix + ".part")
                        with tmp.open("wb") as fh:
                            for chunk in r.iter_content(1 << 18):
                                if chunk:
                                    fh.write(chunk)
                        tmp.replace(local)
                    ok = True
                    break
                except Exception as exc:
                    print(f"  {type(exc).__name__}: {exc}", flush=True)
                    time.sleep(60)
            if ok:
                print(f"  ok {local.name} ({local.stat().st_size:,} B)", flush=True)
                # сразу конвертируем в текст
                txt = local.with_suffix(".txt")
                if not txt.exists():
                    subprocess.run(["pdftotext", "-enc", "UTF-8", str(local), str(txt)],
                                   capture_output=True, timeout=900)
                time.sleep(30 + rnd.randint(0, 30))
            else:
                remaining.append((nid, title, url))
        todo = remaining
        print(f"  раунд {rnd_no}: осталось {len(todo)}", flush=True)
        if not todo:
            break
        time.sleep(300)
    return 0


if __name__ == "__main__":
    sys.exit(main())
