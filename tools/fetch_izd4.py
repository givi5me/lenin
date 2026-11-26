#!/usr/bin/env python3
"""Скачивание 4-го издания «Собрания сочинений» В. И. Ленина (1941-1953).

Источник: marxism-leninism.info — на каждой странице тома лежит PDF оригинала:
  /media/attachments/Lenin_Sochinenia_Tom_{N}_Izd_4.pdf
  /media/attachments/Spravochny_tom_k_4_izdaniyu_..._Chast_{1,2}.pdf
  /media/attachments/Alfavitny_ukazatel_proizvedeniy_voshedshikh_v_PSS_V_I_Lenina.pdf

Из PDF текст вытаскивается pdftotext в UTF-8.
Результат: raw/izdanie_4/<файл>.pdf, text/izdanie_4/tom_NN.txt (+ указатели).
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
DEST = ROOT / "raw" / "izdanie_4"
TXT = ROOT / "text" / "izdanie_4"
INDEX_URL = "https://marxism-leninism.info/all-complete-works/"
UA = "Mozilla/5.0 (X11; Linux x86_64) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA}


def get(url: str, tries: int = 3) -> str:
    for attempt in range(tries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=60)
            r.raise_for_status()
            return r.text
        except Exception:
            time.sleep(2 ** attempt)
    return ""


def slugs() -> list[str]:
    html = get(INDEX_URL)
    out = []
    for m in re.finditer(r'href="(/book/(lenin-complete-4[^"]*))"', html):
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


def page_info(slug: str) -> dict | None:
    html = get("https://marxism-leninism.info" + slug)
    m = re.search(r'/media/attachments/[^"\' >]+', html)
    if not m:
        return None
    pdf = m.group(0).split("?")[0]
    title = ""
    tm = re.search(r"<title>(.*?)</title>", html, re.S)
    if tm:
        title = re.sub(r"\s+", " ", tm.group(1)).strip()
    vol: int | None = None
    if "Spravochny" not in pdf and "Alfavitny" not in pdf:
        pm = re.search(r"Tom_(\d{1,2})_Izd_4", pdf)
        if pm:
            vol = int(pm.group(1))
        else:
            vm = re.search(r"[Тт]ом\s*(\d{1,2})", title)
            if vm:
                vol = int(vm.group(1))
    return {"slug": slug, "pdf": pdf, "title": title, "volume": vol}


def download(info: dict) -> str:
    url = "https://marxism-leninism.info" + info["pdf"]
    DEST.mkdir(parents=True, exist_ok=True)
    name = Path(info["pdf"]).name
    local = DEST / name
    if not local.exists() or local.stat().st_size < 50_000:
        for attempt, pause in enumerate((5, 15, 45)):
            try:
                with requests.get(url + "?force_download=1", headers=HEADERS,
                                  stream=True, timeout=300) as r:
                    if r.status_code != 200:
                        time.sleep(pause)
                        continue
                    tmp = local.with_suffix(local.suffix + ".part")
                    with tmp.open("wb") as fh:
                        for chunk in r.iter_content(1 << 18):
                            if chunk:
                                fh.write(chunk)
                    tmp.replace(local)
                break
            except Exception:
                time.sleep(pause)
        else:
            return f"ERR {name}: загрузка не удалась"
    if not local.exists():
        return f"ERR {name}: нет файла"

    TXT.mkdir(parents=True, exist_ok=True)
    txt_path = local.with_suffix(".txt")
    if not txt_path.exists():
        res = subprocess.run(["pdftotext", "-enc", "UTF-8", str(local), str(txt_path)],
                             capture_output=True, timeout=900)
        if res.returncode != 0 or not txt_path.exists():
            return f"ERR {name}: pdftotext {res.stderr[:100]!r}"
    # приводим к UTF-8 и раскладываем по осмысленным именам
    data = txt_path.read_text(encoding="utf-8", errors="replace")
    if "Alfavitny" in name:
        out_name = "alfavitny_ukazatel.txt"
    elif "Chast_1" in name:
        out_name = "spravochny_tom_1.txt"
    elif "Chast_2" in name:
        out_name = "spravochny_tom_2.txt"
    elif info["volume"]:
        out_name = f"tom_{info['volume']:02d}.txt"
    else:
        out_name = name.replace(".pdf", ".txt")
    (TXT / out_name).write_text(data, encoding="utf-8")
    return f"ok {out_name} ({len(data):,} симв.)"


def main() -> int:
    sl = slugs()
    print(f"== 4-е издание: страниц {len(sl)} ==", flush=True)
    infos = []
    for s in sl:
        info = page_info(s)
        if info:
            infos.append(info)
            print(f"   {info['title'][:70]}  ->  {Path(info['pdf']).name}")
        else:
            print(f"   !! без PDF: {s}")
    print(f"  томов с PDF: {len(infos)}", flush=True)

    results = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {pool.submit(download, i): i for i in infos}
        for fut in as_completed(futs):
            res = fut.result()
            results.append(res)
            print(f"  [{res}]", flush=True)
    print(f"\n  файлов в text/izdanie_4: {len(list(TXT.glob('*.txt')))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
