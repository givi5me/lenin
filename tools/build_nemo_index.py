#!/usr/bin/env python3
"""Векторизация всех фрагментов 55 томов моделью NVIDIA nemotron-3.5-embed-1b (256d).

Возобновляемая: прогресс хранится в index/nemo1b_256.f16.npy + index/nemo1b_done.npy.
Фрагменты, отклонённые фильтром безопасности (HTTP 422), изолируются бисекцией
и помечаются как «пропущенные» (нулевой вектор) — поиск по ним остаётся на локальном индексе.

Ключ берётся из NVIDIA_API_KEY (окружение или ~/.env / .env проекта).
Запуск:  .venv/bin/python -I tools/build_nemo_index.py
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "index" / "search.db"
EMB = ROOT / "index" / "nemo1b_256.f16.npy"
DONE = ROOT / "index" / "nemo1b_done.npy"       # 0 = нет, 1 = готово, 2 = отклонено фильтром
OUT_WEB = ROOT / "docs" / "data" / "nemo_emb.bin.gz"

MODEL = "nvidia/nemotron-3.5-embed-1b"
DIM = 256
BATCH = 64
MAX_CHARS = 2400
URL = "https://integrate.api.nvidia.com/v1/embeddings"


def load_key() -> str:
    key = os.environ.get("NVIDIA_API_KEY", "").strip()
    if key:
        return key
    for p in (ROOT / ".env", Path.home() / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("NVIDIA_API_KEY="):
                    return ln.split("=", 1)[1].strip()
    sys.exit("NVIDIA_API_KEY не найден")


KEY = load_key()


class Rejected(Exception):
    pass


def call_api(texts: list[str]) -> np.ndarray:
    body = json.dumps({
        "input": texts, "model": MODEL, "input_type": "passage",
        "dimensions": DIM, "encoding_format": "float",
    }).encode("utf-8")
    delay = 3.0
    for attempt in range(8):
        req = urllib.request.Request(
            URL, data=body,
            headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.loads(r.read().decode("utf-8"))["data"]
            data.sort(key=lambda d: d["index"])
            return np.array([d["embedding"] for d in data], dtype=np.float32)
        except urllib.error.HTTPError as e:
            if e.code == 422:
                raise Rejected()
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(delay)
            delay = min(delay * 2, 60)
    raise RuntimeError("API недоступен после повторных попыток")


def embed_safe(texts: list[str]) -> list[np.ndarray | None]:
    """Бисекция при отказе фильтра: возвращает вектор или None для отклонённых."""
    try:
        v = call_api(texts)
        return [v[i] for i in range(len(texts))]
    except Rejected:
        if len(texts) == 1:
            return [None]
        mid = len(texts) // 2
        return embed_safe(texts[:mid]) + embed_safe(texts[mid:])


def main() -> int:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    rows = con.execute("SELECT id, work_title, text FROM chunks ORDER BY id").fetchall()
    n = len(rows)
    if EMB.exists() and DONE.exists():
        emb = np.load(EMB, mmap_mode="r+")
        done = np.load(DONE, mmap_mode="r+")
    else:
        emb = np.lib.format.open_memmap(EMB, mode="w+", dtype=np.float16, shape=(n, DIM))
        done = np.lib.format.open_memmap(DONE, mode="w+", dtype=np.uint8, shape=(n,))
    todo = [i for i in range(n) if done[i] == 0]
    print(f"всего {n:,}, осталось {len(todo):,}", flush=True)

    t0 = time.time()
    processed = 0
    for s in range(0, len(todo), BATCH):
        ids = todo[s:s + BATCH]
        texts = [f"{rows[i][1]}. {rows[i][2]}"[:MAX_CHARS] for i in ids]
        vecs = embed_safe(texts)
        for i, v in zip(ids, vecs):
            if v is None:
                emb[i] = 0
                done[i] = 2
            else:
                nv = float(np.linalg.norm(v)) or 1.0
                emb[i] = (v / nv).astype(np.float16)
                done[i] = 1
        processed += len(ids)
        if (s // BATCH) % 10 == 0:
            emb.flush(); done.flush()
            rate = processed / (time.time() - t0)
            eta = (len(todo) - processed) / max(rate, 0.1) / 60
            print(f"  {processed:6,}/{len(todo):,}  {rate:.1f} фрагм./с  ~{eta:.0f} мин осталось", flush=True)
        time.sleep(0.4)
    emb.flush(); done.flush()

    skipped = int((done == 2).sum())
    print(f"готово; отклонено фильтром: {skipped}", flush=True)

    # веб-экспорт: int8 (масштаб 127), header <II (n, dim)
    arr = np.asarray(emb, dtype=np.float32)
    q = np.clip(np.round(arr * 127.0), -127, 127).astype(np.int8)
    blob = struct.pack("<II", n, DIM) + q.tobytes()
    OUT_WEB.write_bytes(gzip.compress(blob, compresslevel=9))
    print(f"{OUT_WEB} ({OUT_WEB.stat().st_size / 1048576:.1f} МБ)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
