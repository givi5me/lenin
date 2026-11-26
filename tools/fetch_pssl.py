#!/usr/bin/env python3
"""Скачивание и конвертация Полного собрания сочинений В. И. Ленина (ПССЛ).

Источники (все — общедоступные зеркала 5-го издания ПССЛ, 1967-1975):
  1. uaio.ru/vil/01.htm ... 55.htm  — все 55 томов в гипертексте (windows-1251)
  2. lenin-ulijanov.narod.ru/NN.zip  — те же 55 томов файлами Word (.doc) + 2 справочных тома
  3. marxists.org/russkij/lenin/    — отдельные произведения (дополнение)

Результат: text/tom_01.txt ... tom_55.txt, text/spravochny_tom_{1,2}.txt,
text/otdelnye_proizvedeniya/*.txt и сводный text/VSE_V_ODINOM_FAYLE.txt (UTF-8).
Исходники остаются в raw/, манифест с provenance — manifest.json.

Запуск:
  /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pssl.py --step uaio
  /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pssl.py --step narod
  /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pssl.py --step mia
  /home/vasiliadi/4/.venv/bin/python -I tools/fetch_pssl.py --step merge
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path("/home/vasiliadi/Lenin")
RAW = ROOT / "raw"
TEXT = ROOT / "text"
UAIO_RAW = RAW / "uaio"
NAROD_RAW = RAW / "narod"
MIA_RAW = RAW / "mia"

UAIO_BASE = "http://www.uaio.ru/vil"
NAROD_BASE = "https://lenin-ulijanov.narod.ru"
MIA_BASE = "https://www.marxists.org/russkij/lenin/"

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
HEADERS = {"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"}

# Том 55 — письма/телеграммы/записки; тома 46-55 — переписка.
VOLUMES = list(range(1, 56))
VOL_DATES = {
    1: "1893-1894", 2: "1895-1897", 3: "Развитие капитализма в России",
    46: "Сентябрь 1917 - декабрь 1917", 55: "1921-1924 (письма, телеграммы, записки)",
}


# --------------------------------------------------------------------------- утилиты
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dest: Path, *, tries: int = 4, timeout: int = 120, min_bytes: int = 256,
          force: bool = False) -> dict:
    """Скачать url -> dest с повторами. Возвращает запись манифеста."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not force and dest.exists() and dest.stat().st_size >= min_bytes:
        return {
            "url": url, "path": str(dest.relative_to(ROOT)),
            "bytes": dest.stat().st_size, "sha256": sha256(dest), "status": "ok",
            "cached": True,
        }
    last_err = ""
    for attempt in range(1, tries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=timeout, stream=True)
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}"
                resp.close()
                raise requests.HTTPError(last_err)
            tmp = dest.with_suffix(dest.suffix + ".part")
            total = 0
            with tmp.open("wb") as fh:
                for chunk in resp.iter_content(1 << 16):
                    if chunk:
                        fh.write(chunk)
                        total += len(chunk)
            resp.close()
            if total < min_bytes:
                last_err = f"слишком мал: {total} байт"
                tmp.unlink(missing_ok=True)
                raise IOError(last_err)
            tmp.replace(dest)
            return {
                "url": url, "path": str(dest.relative_to(ROOT)),
                "bytes": total, "sha256": sha256(dest), "status": "ok",
            }
        except Exception as exc:  # noqa: BLE001
            last_err = f"{type(exc).__name__}: {exc}"
            if attempt < tries:
                time.sleep(min(2 ** attempt, 15))
    return {"url": url, "path": str(dest.relative_to(ROOT)), "status": "error", "error": last_err}


def parallel_downloads(jobs: list[tuple[str, Path]], workers: int = 6) -> list[dict]:
    records: list[dict] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch, url, dest): url for url, dest in jobs}
        for fut in as_completed(futures):
            rec = fut.result()
            records.append(rec)
            flag = "ok " if rec["status"] == "ok" else "ERR"
            size = rec.get("bytes", 0)
            print(f"  [{flag}] {rec['url']}  {size:,} B", flush=True)
    return records


# --------------------------------------------------------------------------- HTML -> TXT
SKIP_TAGS = {"script", "style", "head", "noscript", "title", "meta", "link"}
BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "tr", "table", "blockquote",
    "pre", "center", "hr", "address", "dt", "dd", "section", "article", "figcaption",
}


ENCODING_ALIASES = {
    "koi8": "koi8-r", "koi8r": "koi8-r", "koi8_u": "koi8-u", "koi8-u": "koi8-u",
    "windows-1251": "cp1251", "win-1251": "cp1251", "x-cp1251": "cp1251",
    "windows-1252": "cp1252", "utf8": "utf-8", "utf-8": "utf-8",
    "iso-8859-1": "cp1251", "iso8859-1": "cp1251", "us-ascii": "cp1251",
    "iso-8859-5": "cp1251", "macintosh": "cp1251",
}


def detect_encoding(raw: bytes, default: str = "cp1251") -> str:
    import codecs

    head = raw[:4096].lower()
    m = re.search(rb'charset=["\']?([a-z0-9_-]+)', head)
    if m:
        enc = m.group(1).decode("ascii", "ignore").lower()
        enc = ENCODING_ALIASES.get(enc, enc)
        try:
            codecs.lookup(enc)
            return enc
        except LookupError:
            pass
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return default


def html_to_text(raw: bytes, events: list | None = None) -> str:
    """HTML -> чистый текст. Если передан events, в него пишутся якоря и заголовки:
    ("anchor", name, line) и ("heading", level, text, line).

    Номера строк считаются прямо при выводе и уже учитывают все
    последующие преобразования текста:
      * обрезка пробелов по краям строк;
      * схлопывание трёх и более переводов строк в два.
    Поэтому номер строки события совпадает с номером в готовом файле.
    """
    from lxml import html as lhtml

    enc = detect_encoding(raw)
    text = raw.decode(enc, errors="replace")
    try:
        doc = lhtml.document_fromstring(text)
    except Exception:
        return re.sub(r"<[^>]+>", "", text)

    out: list[str] = []
    line_no = 1          # текущая строка итогового текста
    pending_nl = 0       # переводов строк подряд в итоговом тексте
    started = False      # начался ли содержательный текст

    def emit(s: str) -> None:
        nonlocal line_no, pending_nl, started
        if not s:
            return
        for k, part in enumerate(s.split("\n")):
            if k:
                # перевод строки: в итоговом тексте их не больше двух подряд,
                # а ведущие переводы срезаются вовсе
                if started and pending_nl < 2:
                    pending_nl += 1
                    line_no += 1
                    out.append("\n")
            if part:
                if not started:
                    if not part.strip():
                        continue
                    started = True
                out.append(part)
                # непробельный текст прерывает серию пустых строк
                if part.strip():
                    pending_nl = 0

    def walk(el) -> None:
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if tag in SKIP_TAGS:
            return
        if tag == "br":
            # tail добавляет вызывающий цикл — здесь дублировать нельзя
            emit("\n")
            return
        if tag == "a" and events is not None:
            name = (el.get("name") or el.get("id") or "").strip()
            if name:
                events.append(("anchor", name, line_no))
        block = tag in BLOCK_TAGS
        if block:
            emit("\n")
        start_line = line_no
        title = ""
        if tag in ("h1", "h2", "h3"):
            title = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
        if el.text:
            emit(el.text)
        for child in el:
            walk(child)
            if child.tail:
                emit(child.tail)
        if block:
            emit("\n")
        if title and events is not None:
            events.append(("heading", tag, title, start_line))

    body = doc.find("body")
    walk(body if body is not None else doc)

    s = "".join(out)
    s = s.replace("\xa0", " ").replace(" ", " ").replace(" ", " ")
    s = s.replace("—", "—").replace("–", "–")
    # схлопываем горизонтальные пробелы, сохраняя переносы строк
    s = re.sub(r"[ \t]+", " ", s)
    s = "\n".join(line.strip() for line in s.split("\n"))
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip() + "\n"


def safe_print(text: str) -> None:
    """Печать строки, безопасная для имён с невалидными байтами (surrogateescape)."""
    cleaned = text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    print(cleaned, flush=True)


def doc_to_text(path: Path, outdir: Path) -> Path | None:
    """Конвертация .doc/.rtf -> .txt через LibreOffice (UTF-8)."""
    outdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["HOME"] = "/tmp/lo-profile-lenin"
    Path(env["HOME"]).mkdir(parents=True, exist_ok=True)
    cmd = [
        "libreoffice", "--headless", "--norestore", "--invisible",
        f"-env:UserInstallation=file:///tmp/lo-profile-lenin",
        "--convert-to", "txt:Text (encoded):UTF8",
        "--outdir", str(outdir), str(path),
    ]
    for attempt in range(2):
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=600, env=env)
        except subprocess.TimeoutExpired:
            if attempt == 0:
                continue
            safe = f"таймаут конвертации {path.name}"
            safe_print(f"    ! {safe}")
            return None
        produced = outdir / (path.stem + ".txt")
        if produced.exists() and produced.stat().st_size > 0:
            data = produced.read_text(encoding="utf-8-sig", errors="replace")
            data = re.sub(r"\n{3,}", "\n\n", data)
            return produced
        if attempt == 0:
            continue
        # stderr может содержать битые байты (имена файлов в cp866) — выводим безопасно
        err = (res.stderr or b"")[:300].decode("utf-8", "replace")
        safe_print(f"    ! конвертация не удалась: {path.name}: {err}")
    return None


# --------------------------------------------------------------------------- шаги
def step_uaio() -> list[dict]:
    print("== Шаг 1: uaio.ru — 55 томов ПССЛ (изд. 5) в HTML ==", flush=True)
    UAIO_RAW.mkdir(parents=True, exist_ok=True)
    (TEXT).mkdir(parents=True, exist_ok=True)
    jobs = [(f"{UAIO_BASE}/{i:02d}.htm", UAIO_RAW / f"{i:02d}.htm") for i in VOLUMES]
    records = parallel_downloads(jobs, workers=5)
    for rec in records:
        src = ROOT / rec["path"] if rec["status"] == "ok" else None
        if not src or not src.exists():
            continue
        vol = int(src.stem)
        txt = html_to_text(src.read_bytes())
        (TEXT / f"tom_{vol:02d}.txt").write_text(txt, encoding="utf-8")
        rec["txt"] = str((TEXT / f"tom_{vol:02d}.txt").relative_to(ROOT))
        rec["chars"] = len(txt)
    return records


def step_narod() -> list[dict]:
    print("== Шаг 2: lenin-ulijanov.narod.ru — 55 томов .doc + справочные тома ==", flush=True)
    NAROD_RAW.mkdir(parents=True, exist_ok=True)
    jobs = [(f"{NAROD_BASE}/{i:02d}.zip", NAROD_RAW / f"{i:02d}.zip") for i in VOLUMES]
    jobs += [(f"{NAROD_BASE}/sprav_{i}.zip", NAROD_RAW / f"sprav_{i}.zip") for i in (1, 2)]
    records = parallel_downloads(jobs, workers=5)

    doc_dir = TEXT / "izdanie_5_word"
    doc_dir.mkdir(parents=True, exist_ok=True)
    for rec in records:
        if rec["status"] != "ok":
            continue
        zpath = ROOT / rec["path"]
        stem = zpath.stem
        is_ref = stem.startswith("sprav_")
        target = doc_dir / ("spravochny_tom_%d.txt" % int(stem.replace("sprav_", "")) if is_ref
                            else "tom_%02d.txt" % int(stem))
        if target.exists() and target.stat().st_size > 0:
            rec["txt"] = str(target.relative_to(ROOT))
            rec["chars"] = target.stat().st_size
            rec["status"] = "ok"
            rec["cached_convert"] = True
            continue
        vol_dir = zpath.parent / stem
        vol_dir.mkdir(parents=True, exist_ok=True)
        res = subprocess.run(["unzip", "-o", "-q", str(zpath), "-d", str(vol_dir)],
                             capture_output=True, timeout=300)
        if res.returncode != 0:
            rec["extract_error"] = (res.stderr or b"")[:200].decode("utf-8", "replace")
            continue
        docs = sorted(p for p in vol_dir.rglob("*")
                      if p.suffix.lower() in (".doc", ".rtf", ".docx") and p.is_file())
        if not docs:
            rec["extract_error"] = "нет .doc/.rtf внутри"
            continue
        doc = docs[0]
        # Имена файлов и подкаталогов внутри zip записаны в cp866 — файловая
        # система отдаёт их как surrogateescape, на чём падают LibreOffice и JSON.
        clean = vol_dir / f"{stem}{doc.suffix.lower()}"
        if doc != clean:
            doc.replace(clean)
            doc = clean
        rec["doc"] = str(doc.relative_to(ROOT))
        out = doc_to_text(doc, doc_dir)
        if out:
            out.rename(target)
            rec["txt"] = str(target.relative_to(ROOT))
            rec["chars"] = target.stat().st_size
            print(f"    -> {target.name} ({target.stat().st_size:,} B)", flush=True)
    return records


def step_mia() -> list[dict]:
    print("== Шаг 3: marxists.org/russkij/lenin — отдельные произведения ==", flush=True)
    MIA_RAW.mkdir(parents=True, exist_ok=True)
    index_raw = MIA_RAW / "index.html"
    rec = fetch(MIA_BASE + "index.htm", index_raw, min_bytes=1024)
    records = [rec]
    if rec["status"] != "ok":
        return records
    from lxml import html as lhtml

    page = index_raw.read_bytes().decode(detect_encoding(index_raw.read_bytes()), errors="replace")
    doc = lhtml.document_fromstring(page)
    urls: list[str] = []
    for a in doc.iter("a"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "http")):
            continue
        if not href.lower().endswith((".htm", ".html")):
            continue
        full = MIA_BASE + href
        if full not in urls:
            urls.append(full)
    print(f"  найдено ссылок на отдельные произведения: {len(urls)}", flush=True)

    outdir = TEXT / "otdelnye_proizvedeniya"
    outdir.mkdir(parents=True, exist_ok=True)
    jobs = []
    for i, u in enumerate(urls):
        name = u.replace(MIA_BASE, "").replace("/", "__")
        jobs.append((u, MIA_RAW / name))
    sub_records = parallel_downloads(jobs, workers=5)
    for sub in sub_records:
        if sub["status"] != "ok":
            records.append(sub)
            continue
        src = ROOT / sub["path"]
        txt = html_to_text(src.read_bytes())
        if len(txt) < 200:
            sub["status"] = "skipped_empty"
            records.append(sub)
            continue
        target = outdir / (src.stem + ".txt")
        target.write_text(txt, encoding="utf-8")
        sub["txt"] = str(target.relative_to(ROOT))
        sub["chars"] = len(txt)
        records.append(sub)
    return records


def step_merge() -> None:
    print("== Шаг 4: сводный файл ==", flush=True)
    parts: list[Path] = []
    for i in VOLUMES:
        p = TEXT / f"tom_{i:02d}.txt"
        if p.exists():
            parts.append(p)
    for i in (1, 2):
        p = TEXT / f"spravochny_tom_{i}.txt"
        if p.exists():
            parts.append(p)
    merged = TEXT / "VSE_V_ODINOM_FAYLE.txt"
    with merged.open("w", encoding="utf-8") as out:
        for p in parts:
            out.write("\n\n" + "=" * 78 + "\n")
            out.write(f"### {p.stem.upper()}\n")
            out.write("=" * 78 + "\n\n")
            out.write(p.read_text(encoding="utf-8"))
    print(f"  {merged.name}: {merged.stat().st_size:,} B", flush=True)


def load_manifest() -> list[dict]:
    mpath = ROOT / "manifest.json"
    if mpath.exists() and mpath.stat().st_size > 0:
        return json.loads(mpath.read_text(encoding="utf-8"))
    return []


def save_manifest(records: list[dict]) -> None:
    mpath = ROOT / "manifest.json"
    old = load_manifest()
    merged = {r["url"]: r for r in old if r.get("url")}
    for r in records:
        if r.get("url"):
            merged[r["url"]] = r
    out = sorted(merged.values(), key=lambda r: r["url"])
    mpath.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in out if r.get("status") == "ok")
    print(f"  манифест: {ok}/{len(out)} успешных записей -> manifest.json", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--step", required=True,
                    choices=["uaio", "narod", "mia", "merge", "manifest", "all"])
    args = ap.parse_args()

    steps = ["uaio", "narod", "mia", "merge"] if args.step == "all" else [args.step]
    records: list[dict] = []
    for step in steps:
        if step == "uaio":
            records += step_uaio()
        elif step == "narod":
            records += step_narod()
        elif step == "mia":
            records += step_mia()
        elif step == "merge":
            step_merge()
        if step != "merge":
            save_manifest(records)
    return 0


if __name__ == "__main__":
    sys.exit(main())
