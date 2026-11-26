#!/usr/bin/env python3
"""Построение гибридного (семантического + полнотекстового) поискового индекса
по всем 55 томам 5-го издания ПССЛ.

Создаёт два набора индексных данных из единого разбиения на фрагменты:
  1. Локальный индекс для CLI (`tools/search.py`):
     - index/search.db          — SQLite + FTS5 (BM25, точные фразы, метаданные)
     - index/embeddings.f16.npy — матрица эмбеддингов (N, 256) float16
  2. Компактный веб-индекс для статического сайта GitHub Pages (`docs/data/`):
     - docs/data/vocab.json.gz      — словарь Unigram для браузерного кодировщика
     - docs/data/tok_emb.bin.gz     — int8-векторы токенов (128d Matryoshka)
     - docs/data/chunk_emb.bin.gz   — int8-векторы всех фрагментов 55 томов (128d)
     - docs/data/meta.json.gz       — тома, произведения и координаты фрагментов
     - docs/data/lex_index.json.gz  — компактный инвертированный индекс основ слов
     - docs/data/vols/v01..v55.json.gz — тексты фрагментов по томам для чтения

Запуск:
    .venv/bin/python -I tools/build_search_index.py
"""
from __future__ import annotations

import gzip
import json
import re
import sqlite3
import struct
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
from model2vec import StaticModel

ROOT = Path("/home/vasiliadi/Lenin")
TEXT_DIR = ROOT / "text"
INDEX_DIR = ROOT / "index"
DOCS_DATA = ROOT / "docs" / "data"
VOLS_OUT = DOCS_DATA / "vols"

MODEL_NAME = "minishlab/potion-multilingual-128M"
WEB_DIM = 128
TARGET_WORDS = 250
MAX_WORDS = 360
MIN_WORDS = 10

WORD_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)
MARK_RE = re.compile(r"^\s*(\d{1,3})\s*$")
LENIN_HEAD_RE = re.compile(r"^\s*В\.\s*И\.\s*ЛЕНИН\s*$")
HYPH_END_RE = re.compile(r"(?<=[А-Яа-яЁёA-Za-z])[-¬­‐‑]$")
SENT_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z«„(\d])")

NOTES_SECTION_RE = re.compile(
    r"^\s*(ПРИМЕЧАНИЯ|УКАЗАТЕЛЬ\s+ИМЕН|ДАТЫ\s+ЖИЗНИ\s+И\s+ДЕЯТЕЛЬНОСТИ|"
    r"УКАЗАТЕЛЬ\s+ЛИТЕРАТУРНЫХ\s+РАБОТ|УКАЗАТЕЛЬ\s+ПЕРИОДИЧЕСКИХ|"
    r"СПИСОК\s+РАБОТ,?\s+ВОЗМОЖНО|СПИСОК\s+ИЗДАНИЙ|СПИСОК\s+ОПЕЧАТОК|"
    r"СОДЕРЖАНИЕ|ИЛЛЮСТРАЦИИ)\b",
    re.IGNORECASE,
)

SKIP_LINE_RE = re.compile(
    r"^\s*(В\.\s*И\.\s*ЛЕНИН|ЛЕНИН|ПОЛНОЕ\s+СОБРАНИЕ\s+СОЧИНЕНИЙ|"
    r"ИЗДАНИЕ\s+ПЯТОЕ|ИНСТИТУТ\s+МАРКСИЗМА-ЛЕНИНИЗМА.*|"
    r"ИЗДАТЕЛЬСТВО\s+ПОЛИТИЧЕСКОЙ\s+ЛИТЕРАТУРЫ|МОСКВА\s*[·•-]?\s*\d{4}|"
    r"ПРОЛЕТАРИИ\s+ВСЕХ\s+СТРАН.*|ПЕЧАТАЕТСЯ\s+ПО\s+ПОСТАНОВЛЕНИЮ.*|"
    r"Уменьшено)\s*$",
    re.IGNORECASE,
)

CYR_RE = re.compile(r"[\u0400-\u04ff]")
ASCII_LAT_RE = re.compile(r"^[▁\u0020-\u007e\u00a0-\u024f«»—–„“№…]+$")


def _upper_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return (sum(1 for c in letters if c.isupper()) / len(letters)) if letters else 0.0


def _norm_key(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", s.lower().replace("ё", "е"))


def _next_nonempty(lines: list[str], idx: int, count: int = 3) -> list[str]:
    out = []
    for ln in lines[idx + 1:idx + 12]:
        s = ln.strip()
        if s:
            out.append(s)
            if len(out) >= count:
                break
    return out


def build_line_to_page(lines: list[str]) -> tuple[list[int], set[int]]:
    """Возвращает (page_at_line[0..len-1], set_of_page_marker_line_indices)."""
    all_marks: list[tuple[int, int, bool, bool]] = []
    for i, line in enumerate(lines):
        m = MARK_RE.match(line)
        if not m:
            continue
        n = int(m.group(1))
        if not (1 <= n <= 850):
            continue
        nxt = _next_nonempty(lines, i, 3)
        is_lenin = any(LENIN_HEAD_RE.match(s) for s in nxt)
        is_upper = any(_upper_ratio(s) >= 0.7 for s in nxt)
        all_marks.append((i, n, is_lenin, is_upper))

    selected: list[tuple[int, int]] = []
    even_marks = [(i, n) for i, n, is_l, _ in all_marks if is_l]
    if len(even_marks) >= 10:
        m_len = len(even_marks)
        dp_len = [1] * m_len
        dp_prev = [-1] * m_len
        for j in range(m_len):
            _, pj = even_marks[j]
            for i in range(j):
                _, pi = even_marks[i]
                if pi < pj and dp_len[i] + 1 > dp_len[j]:
                    dp_len[j] = dp_len[i] + 1
                    dp_prev[j] = i
        best_j = max(range(m_len), key=lambda k: dp_len[k])
        chain: list[tuple[int, int]] = []
        while best_j != -1:
            chain.append(even_marks[best_j])
            best_j = dp_prev[best_j]
        chain.reverse()

        prev_lim = chain[0][0]
        leading: list[tuple[int, int]] = []
        for n in range(chain[0][1] - 1, 0, -1):
            cands = [(i, u) for i, m, _, u in all_marks if i < prev_lim and m == n]
            if cands:
                ucands = [c for c in cands if c[1]]
                chosen = (ucands[-1] if ucands else cands[-1])[0]
                leading.append((chosen, n))
                prev_lim = chosen
        leading.reverse()
        selected.extend(leading)

        for k, (l1, p1) in enumerate(chain):
            selected.append((l1, p1))
            if k + 1 >= len(chain):
                break
            l2, p2 = chain[k + 1]
            prev_idx = l1
            for n in range(p1 + 1, p2):
                cands = [(i, u) for i, m, _, u in all_marks if prev_idx < i < l2 and m == n]
                if cands:
                    ucands = [c for c in cands if c[1]]
                    chosen = (ucands[0] if ucands else cands[0])[0]
                    selected.append((chosen, n))
                    prev_idx = chosen

        prev_idx, last_p = chain[-1]
        for n in range(last_p + 1, last_p + 120):
            cands = [(i, u) for i, m, _, u in all_marks if i > prev_idx and m == n]
            if cands:
                ucands = [c for c in cands if c[1]]
                chosen = (ucands[0] if ucands else cands[0])[0]
                selected.append((chosen, n))
                prev_idx = chosen
    else:
        seen = set()
        for i, n, _, _ in all_marks:
            if n not in seen:
                seen.add(n)
                selected.append((i, n))

    page_at = [1] * len(lines)
    marker_lines = {i for i, _ in selected}
    cur_p = 1
    sel_idx = 0
    for li in range(len(lines)):
        while sel_idx < len(selected) and selected[sel_idx][0] <= li:
            cur_p = selected[sel_idx][1]
            sel_idx += 1
        page_at[li] = cur_p
    return page_at, marker_lines


def load_vol_titles() -> dict[int, str]:
    out: dict[int, str] = {}
    tsv = TEXT_DIR / "izdanie_5_pss" / "TOMAH_TITLES.tsv"
    if tsv.exists():
        for ln in tsv.read_text(encoding="utf-8").splitlines()[1:]:
            if "\t" in ln:
                k, v = ln.split("\t", 1)
                if k.strip().isdigit():
                    out[int(k.strip())] = v.strip()
    return out


def split_long_paragraph(text: str, line_no: int, page_no: int) -> list[tuple[str, int, int, int]]:
    """Делит слишком длинный абзац по границам предложений."""
    sents = SENT_SPLIT_RE.split(text)
    if len(sents) <= 1:
        words = text.split()
        res = []
        for i in range(0, len(words), TARGET_WORDS):
            part = " ".join(words[i:i + TARGET_WORDS])
            res.append((part, len(words[i:i + TARGET_WORDS]), line_no, page_no))
        return res
    out = []
    buf: list[str] = []
    wcnt = 0
    for s in sents:
        sw = len(WORD_RE.findall(s))
        if buf and wcnt + sw > MAX_WORDS:
            out.append((" ".join(buf), wcnt, line_no, page_no))
            buf = [s]
            wcnt = sw
        else:
            buf.append(s)
            wcnt += sw
    if buf:
        out.append((" ".join(buf), wcnt, line_no, page_no))
    return out


def parse_volume_chunks(
    vol: int,
    vol_works: list[dict],
    vol_headings: list[dict],
    works_registry: list[list],
    work_key_to_id: dict[tuple[int, str], int],
) -> list[dict]:
    path = TEXT_DIR / f"tom_{vol:02d}.txt"
    raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    page_at, marker_lines = build_line_to_page(raw_lines)

    # Частоты строк для фильтрации повторяющихся колонтитулов
    freq: dict[str, int] = {}
    for ln in raw_lines:
        s = ln.strip()
        if s:
            k = _norm_key(s)
            if k:
                freq[k] = freq.get(k, 0) + 1

    heading_lines_1based = {int(h["line"]) for h in vol_headings}

    # События смены произведения / справочного раздела (1-based line -> info)
    events_by_line: dict[int, tuple[str, int, int]] = {}
    # Сначала общие заголовки для ловли ПРИМЕЧАНИЯ / УКАЗАТЕЛЬ ИМЕН
    for h in vol_headings:
        ln1 = int(h["line"])
        t = h["title"].strip()
        if NOTES_SECTION_RE.match(t):
            events_by_line[ln1] = (t, 1, page_at[min(len(raw_lines) - 1, max(0, ln1 - 1))])

    # Затем самостоятельные работы из index/works.json
    cur_main_title = f"Том {vol}. Вводные материалы"
    for w in vol_works:
        ln1 = int(w["line"])
        t = w["title"].strip()
        lvl = w.get("level", "h2")
        pg = int(w["page"]) if str(w.get("page", "")).isdigit() else page_at[min(len(raw_lines) - 1, max(0, ln1 - 1))]
        if NOTES_SECTION_RE.match(t):
            events_by_line[ln1] = (t, 1, pg)
            continue
        if lvl in ("h1", "h2"):
            cur_main_title = t
            events_by_line[ln1] = (t, 0, pg)
        elif lvl == "h3":
            # Подраздел внутри крупной работы: сохраняем связь с основной работой
            if cur_main_title and not cur_main_title.startswith("Том "):
                combined = f"{cur_main_title} — {t}" if len(cur_main_title) + len(t) < 140 else cur_main_title
            else:
                combined = t
            events_by_line.setdefault(ln1, (combined, 0, pg))

    def get_work_id(title: str, page: int, line1: int) -> int:
        key = (vol, title)
        wid = work_key_to_id.get(key)
        if wid is None:
            wid = len(works_registry)
            work_key_to_id[key] = wid
            works_registry.append([vol, page, line1, title])
        return wid

    # Собираем абзацы с точными координатами
    paragraphs: list[tuple[int, int, int, int, int, str]] = []
    # (work_id, is_notes, page_start, line_start, line_end, para_text)
    active_title = f"Том {vol}. Предисловие"
    active_notes = 0
    active_work_id = get_work_id(active_title, 1, 1)

    buf_lines: list[str] = []
    buf_start_line = 1
    buf_start_page = 1
    buf_last_line = 1

    def flush_para():
        nonlocal buf_lines
        if not buf_lines:
            return
        # Склеиваем переносы строк внутри абзаца
        merged = ""
        for part in buf_lines:
            if not merged:
                merged = part
            elif HYPH_END_RE.search(merged) and part and part[0].islower():
                merged = merged[:-1] + part
            else:
                merged = merged + " " + part
        merged = re.sub(r"\s+", " ", merged).strip()
        buf_lines = []
        if merged:
            paragraphs.append((
                active_work_id, active_notes, buf_start_page,
                buf_start_line, buf_last_line, merged
            ))

    for idx0, raw in enumerate(raw_lines):
        ln1 = idx0 + 1
        if ln1 in events_by_line:
            flush_para()
            new_title, new_notes, ev_pg = events_by_line[ln1]
            # Если уже начался блок примечаний в конце тома, назад в основной текст не выходим
            if active_notes == 1 and ln1 > len(raw_lines) * 0.65:
                active_notes = 1
            else:
                active_notes = new_notes
            active_title = new_title
            active_work_id = get_work_id(active_title, ev_pg, ln1)

        s = raw.strip()
        if not s:
            flush_para()
            continue

        # Явный заголовок ПРИМЕЧАНИЯ / УКАЗАТЕЛЬ ИМЕН даже если его не было в events
        if NOTES_SECTION_RE.match(s) and _upper_ratio(s) >= 0.7 and len(s) < 80:
            flush_para()
            active_notes = 1
            active_title = s
            active_work_id = get_work_id(active_title, page_at[idx0], ln1)
            continue

        # Пропускаем номера страниц и колонтитулы
        if idx0 in marker_lines or MARK_RE.match(s):
            continue
        if SKIP_LINE_RE.match(s):
            continue
        if ln1 not in heading_lines_1based:
            k = _norm_key(s)
            if freq.get(k, 0) >= 3 and _upper_ratio(s) > 0.65 and len(s) < 95:
                continue

        if not buf_lines:
            buf_start_line = ln1
            buf_start_page = page_at[idx0]
        buf_lines.append(s)
        buf_last_line = ln1

    flush_para()

    # Группируем абзацы в семантические фрагменты (~250 слов)
    chunks: list[dict] = []
    cur_wid = -1
    cur_notes = 0
    cur_paras: list[str] = []
    cur_words = 0
    c_page = 1
    c_lstart = 1
    c_lend = 1

    def emit_chunk():
        nonlocal cur_paras, cur_words
        if not cur_paras:
            return
        text = "\n\n".join(cur_paras).strip()
        wcount = len(WORD_RE.findall(text))
        cur_paras = []
        cur_words = 0
        if wcount < 5:
            return
        # Слишком короткий хвостовой кусок приклеиваем к предыдущему фрагменту той же работы
        if wcount < MIN_WORDS and chunks and chunks[-1]["work_id"] == cur_wid:
            chunks[-1]["text"] += "\n\n" + text
            chunks[-1]["line_end"] = c_lend
            return
        chunks.append({
            "vol": vol,
            "page": c_page,
            "line_start": c_lstart,
            "line_end": c_lend,
            "work_id": cur_wid,
            "is_notes": cur_notes,
            "text": text,
        })

    for wid, notes, pg, ls, le, ptext in paragraphs:
        pw = len(WORD_RE.findall(ptext))
        if pw == 0:
            continue
        if wid != cur_wid or notes != cur_notes:
            emit_chunk()
            cur_wid = wid
            cur_notes = notes

        if pw > MAX_WORDS:
            emit_chunk()
            for sub_txt, _, sub_ln, sub_pg in split_long_paragraph(ptext, ls, pg):
                cur_paras = [sub_txt]
                c_page = sub_pg
                c_lstart = sub_ln
                c_lend = le
                emit_chunk()
            continue

        if cur_paras and cur_words + pw > TARGET_WORDS:
            emit_chunk()

        if not cur_paras:
            c_page = pg
            c_lstart = ls
        cur_paras.append(ptext)
        cur_words += pw
        c_lend = le

    emit_chunk()
    return chunks


def write_gz_bytes(path: Path, raw: bytes) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    gz = gzip.compress(raw, compresslevel=9)
    path.write_bytes(gz)
    return len(gz)


def write_gz_json(path: Path, obj: object) -> int:
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return write_gz_bytes(path, raw)


def export_web_vocab_and_tokens(model: StaticModel, corpus_ascii_words: set[str]) -> None:
    """Экспортирует компактный словарь Unigram и int8-матрицу токенов (128d)."""
    tok_json = json.loads(model.tokenizer.to_str())
    vocab = tok_json["model"]["vocab"]  # [[piece, score], ...]
    emb = model.embedding  # (V, 256)

    kept_ids = [0, 1]
    ascii_cands: list[tuple[float, int]] = []
    for idx in range(2, len(vocab)):
        piece, sc = vocab[idx]
        clean_p = piece.lstrip("▁").lower()
        if CYR_RE.search(piece):
            kept_ids.append(idx)
        elif ASCII_LAT_RE.match(piece):
            if len(piece.lstrip("▁")) <= 2 or clean_p in corpus_ascii_words:
                kept_ids.append(idx)
            else:
                ascii_cands.append((float(sc), idx))

    ascii_cands.sort(reverse=True)
    kept_ids.extend(idx for _, idx in ascii_cands[:6000])
    kept_ids = sorted(set(kept_ids))

    pieces_out = [[vocab[i][0], round(float(vocab[i][1]), 5)] for i in kept_ids]
    max_len = max(len(p[0]) for p in pieces_out)
    v_sz = write_gz_json(DOCS_DATA / "vocab.json.gz", {
        "max_len": max_len,
        "unk_id": 1,
        "pieces": pieces_out,
    })

    sub_emb = emb[kept_ids, :WEB_DIM].astype(np.float32)
    scales = np.max(np.abs(sub_emb), axis=1, keepdims=True)
    scales_safe = np.where(scales == 0.0, 1.0, scales)
    q_int8 = np.clip(np.round(sub_emb / scales_safe * 127.0), -127, 127).astype(np.int8)
    scales_f16 = scales.squeeze(1).astype(np.float16)

    header = struct.pack("<II", len(kept_ids), WEB_DIM)
    blob = header + scales_f16.tobytes() + q_int8.tobytes()
    e_sz = write_gz_bytes(DOCS_DATA / "tok_emb.bin.gz", blob)
    print(f"  веб-словарь: {len(kept_ids):,} токенов -> vocab.json.gz ({v_sz/1024:.0f} КБ), "
          f"tok_emb.bin.gz ({e_sz/1048576:.2f} МБ)")


def build_lexical_stem_index(chunks: list[dict], works_registry: list[list]) -> None:
    """Компактный инвертированный индекс 7-буквенных основ для гибридного поиска в браузере."""
    postings: dict[str, list[int]] = defaultdict(list)
    n_chunks = len(chunks)
    max_df = max(500, int(n_chunks * 0.14))  # отсекаем сверхчастотные стоп-слова

    for cid, ch in enumerate(chunks):
        wtitle = works_registry[ch["work_id"]][3]
        combined = (wtitle + " " + ch["text"]).lower().replace("ё", "е")
        stems = {w[:7] for w in WORD_RE.findall(combined) if len(w) >= 4 and not w.isdigit()}
        for st in stems:
            postings[st].append(cid)

    compact: dict[str, list[int]] = {}
    for st, ids in postings.items():
        df = len(ids)
        if df < 2 or df > max_df:
            continue
        deltas = [ids[0]]
        for k in range(1, df):
            deltas.append(ids[k] - ids[k - 1])
        compact[st] = deltas

    sz = write_gz_json(DOCS_DATA / "lex_index.json.gz", compact)
    print(f"  лексический индекс: {len(compact):,} основ -> lex_index.json.gz ({sz/1048576:.2f} МБ)")


def main() -> int:
    t0 = time.time()
    INDEX_DIR.mkdir(parents=True, exist_ok=True)
    VOLS_OUT.mkdir(parents=True, exist_ok=True)

    works_raw = json.loads((INDEX_DIR / "works.json").read_text(encoding="utf-8"))
    headings_raw = json.loads((INDEX_DIR / "headings_all.json").read_text(encoding="utf-8"))
    vol_titles = load_vol_titles()

    works_by_vol: dict[int, list[dict]] = defaultdict(list)
    for w in works_raw:
        works_by_vol[int(w["volume"])].append(w)
    heads_by_vol: dict[int, list[dict]] = defaultdict(list)
    for h in headings_raw:
        heads_by_vol[int(h["volume"])].append(h)

    print("== 1. Нарезка 55 томов на смысловые фрагменты ==", flush=True)
    all_chunks: list[dict] = []
    works_registry: list[list] = []
    work_key_to_id: dict[tuple[int, str], int] = {}
    vols_meta: list[list] = []
    corpus_ascii_words: set[str] = set()

    for vol in range(1, 56):
        v_chunks = parse_volume_chunks(
            vol, works_by_vol[vol], heads_by_vol[vol],
            works_registry, work_key_to_id,
        )
        start_id = len(all_chunks)
        vol_texts: list[str] = []
        for local_idx, ch in enumerate(v_chunks):
            ch["id"] = len(all_chunks)
            ch["local_idx"] = local_idx
            all_chunks.append(ch)
            vol_texts.append(ch["text"])
            for m in re.finditer(r"[a-z]{3,20}", ch["text"].lower()):
                corpus_ascii_words.add(m.group(0))

        v_sz = write_gz_json(VOLS_OUT / f"v{vol:02d}.json.gz", vol_texts)
        subtitle = vol_titles.get(vol, "")
        vols_meta.append([vol, subtitle, start_id, len(v_chunks)])
        if vol % 5 == 0 or vol == 1:
            print(f"  том {vol:02d}: {len(v_chunks):4d} фрагм. (v{vol:02d}.json.gz = {v_sz/1024:.0f} КБ) | {subtitle[:45]}",
                  flush=True)

    n_total = len(all_chunks)
    n_main = sum(1 for c in all_chunks if c["is_notes"] == 0)
    print(f"  всего фрагментов: {n_total:,} (основной текст Ленина: {n_main:,}, "
          f"примечания/указатели: {n_total - n_main:,}); работ/разделов: {len(works_registry):,}",
          flush=True)

    print("\n== 2. Загрузка модели эмбеддингов и расчёт векторов ==", flush=True)
    model = StaticModel.from_pretrained(MODEL_NAME, force_download=False, quantize_to="float16")
    dim_full = model.embedding.shape[1]

    emb_path = INDEX_DIR / "embeddings.f16.npy"
    mmap_f16 = np.lib.format.open_memmap(
        emb_path, mode="w+", dtype=np.float16, shape=(n_total, dim_full)
    )
    web_emb_i8 = np.empty((n_total, WEB_DIM), dtype=np.int8)

    batch_size = 512
    t_enc = time.time()
    for i in range(0, n_total, batch_size):
        batch = all_chunks[i:i + batch_size]
        texts = [f"{works_registry[c['work_id']][3]}. {c['text']}" for c in batch]
        vecs = model.encode(texts, use_multiprocessing=False).astype(np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        vecs_norm = vecs / np.where(norms == 0.0, 1.0, norms)
        mmap_f16[i:i + len(batch)] = vecs_norm.astype(np.float16)

        v128 = vecs[:, :WEB_DIM]
        n128 = np.linalg.norm(v128, axis=1, keepdims=True)
        v128_norm = v128 / np.where(n128 == 0.0, 1.0, n128)
        web_emb_i8[i:i + len(batch)] = np.clip(
            np.round(v128_norm * 127.0), -127, 127
        ).astype(np.int8)

        if (i // batch_size) % 10 == 0 or i + len(batch) == n_total:
            done = i + len(batch)
            elapsed = time.time() - t_enc
            rate = done / max(0.01, elapsed)
            print(f"  векторизовано {done:6,}/{n_total:,} ({rate:.0f} фрагм./с)", flush=True)

    mmap_f16.flush()
    del mmap_f16

    print("\n== 3. Экспорт компактного веб-индекса в docs/data/ ==", flush=True)
    export_web_vocab_and_tokens(model, corpus_ascii_words)
    del model

    chunk_header = struct.pack("<II", n_total, WEB_DIM)
    c_sz = write_gz_bytes(DOCS_DATA / "chunk_emb.bin.gz", chunk_header + web_emb_i8.tobytes())
    print(f"  векторы фрагментов: chunk_emb.bin.gz ({c_sz/1048576:.2f} МБ)")
    del web_emb_i8

    meta_obj = {
        "model": MODEL_NAME,
        "dim": WEB_DIM,
        "total_chunks": n_total,
        "main_chunks": n_main,
        "vols": vols_meta,
        "works": works_registry,
        "chunks": {
            "vol": [c["vol"] for c in all_chunks],
            "page": [c["page"] for c in all_chunks],
            "line": [c["line_start"] for c in all_chunks],
            "work": [c["work_id"] for c in all_chunks],
            "notes": [c["is_notes"] for c in all_chunks],
            "lidx": [c["local_idx"] for c in all_chunks],
        },
    }
    m_sz = write_gz_json(DOCS_DATA / "meta.json.gz", meta_obj)
    print(f"  метаданные: meta.json.gz ({m_sz/1024:.0f} КБ)")

    build_lexical_stem_index(all_chunks, works_registry)

    print("\n== 4. Сборка локальной базы SQLite + FTS5 (index/search.db) ==", flush=True)
    db_path = INDEX_DIR / "search.db"
    if db_path.exists():
        db_path.unlink()
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA journal_mode = OFF;")
    con.execute("PRAGMA synchronous = OFF;")
    con.executescript("""
        CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY,
            volume INTEGER NOT NULL,
            page INTEGER NOT NULL,
            line_start INTEGER NOT NULL,
            line_end INTEGER NOT NULL,
            is_notes INTEGER NOT NULL,
            work_title TEXT NOT NULL,
            text TEXT NOT NULL
        );
        CREATE INDEX idx_chunks_vol ON chunks(volume, is_notes);
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            work_title,
            text,
            content='chunks',
            content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );
    """)
    con.executemany(
        "INSERT INTO meta(key, value) VALUES (?, ?)",
        [
            ("model", MODEL_NAME),
            ("dim", str(dim_full)),
            ("total_chunks", str(n_total)),
            ("main_chunks", str(n_main)),
        ],
    )
    con.executemany(
        "INSERT INTO chunks(id, volume, page, line_start, line_end, is_notes, work_title, text) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            (
                c["id"], c["vol"], c["page"], c["line_start"], c["line_end"],
                c["is_notes"], works_registry[c["work_id"]][3], c["text"]
            )
            for c in all_chunks
        ),
    )
    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild');")
    con.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize');")
    con.commit()
    con.close()
    print(f"  SQLite FTS5: {db_path} ({db_path.stat().st_size/1048576:.1f} МБ)")
    print(f"  Эмбеддинги CLI: {emb_path} ({emb_path.stat().st_size/1048576:.1f} МБ)")
    print(f"\nГотово за {time.time() - t0:.1f} с.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
