#!/usr/bin/env python3
"""Скачивание 1-го издания «Собрания сочинений» В. И. Ленина с istmat.org.

istmat.org/node/59373 — корень: «Ленин В.И. Собрание сочинений. 1 изд.»,
внутри — узлы на все 20 томов (26 книг) + предметный, библиографический
и систематический указатели к 1-му изданию.

Каждый узел отдаёт .pdf (скан с OCR-слоем) и .djvu.
Из PDF текст вытаскивается pdftotext в UTF-8.

Результат:
  raw/izdanie_1/<node>/...pdf + .txt
  text/izdanie_1/tom_NN[_ch_N].txt, text/izdanie_1/ukazateli/*.txt
"""
from __future__ import annotations

import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
DEST = ROOT / "raw" / "izdanie_1"
TXT = ROOT / "text" / "izdanie_1"
PARENT = "https://istmat.org/node/59373"
UA = "Mozilla/5.0 (X11; Linux x86_64) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA}

VOL_RE = re.compile(r"1\s*изд\.?\s*Том\s*(\d{1,2})", re.IGNORECASE)
CH_RE = re.compile(r"ч\.\s*(\d)", re.IGNORECASE)


def get(url: str, tries: int = 3) -> str:
    for attempt in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=60)
            r.raise_for_status()
            return r.text
        except Exception:
            time.sleep(2 ** attempt)
    return ""


def child_nodes() -> list[tuple[str, str]]:
    """(node_id, название) для всех томов 1-го издания на корневой странице."""
    html = get(PARENT)
    out: list[tuple[str, str]] = []
    for m in re.finditer(r'href="(/node/(\d+))"[^>]*>\s*([^<]{5,160}?)\s*<', html):
        href, nid, title = m.group(1), m.group(2), m.group(3).strip()
        if "Собрание сочинений. 1 изд" not in title and "указател" not in title.lower():
            continue
        if not re.search(r"Том\s*\d|указател", title, re.IGNORECASE):
            continue
        out.append((nid, re.sub(r"\s+", " ", title)))
    # уникальные по id, сохраняя порядок
    seen, uniq = set(), []
    for nid, title in out:
        if nid in seen:
            continue
        seen.add(nid)
        uniq.append((nid, title))
    return uniq


def files_of(node: str) -> list[str]:
    html = get(f"https://istmat.org/node/{node}")
    return [u for u in re.findall(r'href="(https://istmat\.org/files/uploads/[^"]+)"', html)
            if u.lower().endswith((".pdf", ".djvu"))]


def safe_name(title: str, node: str, url: str) -> str:
    m = VOL_RE.search(title)
    ch = CH_RE.search(title)
    suffix = Path(url).suffix.lower()
    if m:
        base = f"tom_{int(m.group(1)):02d}"
        if ch:
            base += f"_ch_{ch.group(1)}"
    else:
        base = "ukazatel"
    return f"{base}{suffix}"


def process(node: str, title: str) -> str:
    outdir = DEST / node
    outdir.mkdir(parents=True, exist_ok=True)
    files = files_of(node)
    pdfs = [f for f in files if f.lower().endswith(".pdf")]
    if not pdfs:
        return f"ERR {node}: нет pdf"
    url = pdfs[0]
    local = outdir / safe_name(title, node, url)
    if not local.exists() or local.stat().st_size < 100_000:
        last = ""
        for attempt, pause in enumerate((5, 15, 45, 90)):
            try:
                with requests.get(url, headers=HEADERS, stream=True, timeout=300) as r:
                    if r.status_code != 200:
                        last = f"HTTP {r.status_code}"
                        r.close()
                        time.sleep(pause)
                        continue
                    tmp = local.with_suffix(local.suffix + ".part")
                    with tmp.open("wb") as fh:
                        for chunk in r.iter_content(1 << 18):
                            if chunk:
                                fh.write(chunk)
                    tmp.replace(local)
                break
            except Exception as exc:
                last = f"{type(exc).__name__}: {exc}"
                time.sleep(pause)
        else:
            return f"ERR {node}: загрузка не удалась ({last})"
    txt_path = local.with_suffix(".txt")
    if not txt_path.exists():
        res = subprocess.run(["pdftotext", "-enc", "UTF-8", str(local), str(txt_path)],
                             capture_output=True, timeout=600)
        if res.returncode != 0 or not txt_path.exists():
            return f"ERR {node}: pdftotext {res.stderr[:80]!r}"
    size = txt_path.stat().st_size
    return f"ok {node} {title[:58]} -> {local.name} ({size:,} B)"


def main() -> int:
    nodes = child_nodes()
    print(f"== 1-е издание: найдено узлов {len(nodes)} ==", flush=True)
    for nid, title in nodes:
        print(f"   /node/{nid}  {title}")
    TXT.mkdir(parents=True, exist_ok=True)

    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(process, nid, title): (nid, title) for nid, title in nodes}
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            print(f"  [{res}]", flush=True)

    # раскладываем тексты по осмысленным именам
    for nid, title in nodes:
        d = DEST / nid
        txts = sorted(d.glob("*.txt"))
        if not txts:
            continue
        src = txts[0]
        m = VOL_RE.search(title)
        ch = CH_RE.search(title)
        if m:
            name = f"tom_{int(m.group(1)):02d}" + (f"_ch_{ch.group(1)}" if ch else "") + ".txt"
        else:
            slug = re.sub(r"[^а-яa-z0-9]+", "_", title.lower()).strip("_")[:60]
            name = f"ukazatel_{slug}.txt"
        (TXT / name).write_text(src.read_text(encoding="utf-8", errors="replace"),
                                encoding="utf-8")
    print(f"\n  файлов в text/izdanie_1: {len(list(TXT.glob('*.txt')))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
