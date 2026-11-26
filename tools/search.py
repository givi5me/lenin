#!/usr/bin/env python3
"""Локальный семантический, полнотекстовый (FTS5) и гибридный поиск
по всем 55 томам 5-го издания Полного собрания сочинений В. И. Ленина.

Примеры запуска:
    .venv/bin/python tools/search.py "отмирание государства при коммунизме"
    .venv/bin/python tools/search.py "электрификация всей страны" --mode semantic -k 5
    .venv/bin/python tools/search.py "шаг вперед два шага назад" --mode fts --vol 8
    .venv/bin/python tools/search.py -i   # интерактивный режим (мгновенные ответы)
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV_PY = ROOT / ".venv" / "bin" / "python"

# Автопереключение на локальное виртуальное окружение .venv при запуске системным python3
try:
    import numpy as np
except ImportError:
    if VENV_PY.exists() and Path(sys.executable).resolve() != VENV_PY.resolve():
        os.execv(str(VENV_PY), [str(VENV_PY), *sys.argv])
    sys.stderr.write(
        "Ошибка: не найден пакет numpy.\n"
        f"Запустите через {VENV_PY} или установите зависимости из requirements.txt.\n"
    )
    sys.exit(1)

INDEX_DIR = ROOT / "index"
DB_PATH = INDEX_DIR / "search.db"
EMB_PATH = INDEX_DIR / "embeddings.f16.npy"
NEMO_EMB_PATH = INDEX_DIR / "nemo1b_256.f16.npy"
META_GZ_PATH = ROOT / "docs" / "data" / "meta.json.gz"
NEMO_MODEL = "nvidia/nemotron-3.5-embed-1b"
NEMO_WORKER_URL = "https://lenin-embed.lenin-pssl.workers.dev/embed"
WORD_RE = re.compile(r"[0-9a-zа-яё]+", re.IGNORECASE)


def _load_nvidia_key() -> str:
    k = os.environ.get("NVIDIA_API_KEY", "").strip()
    if k:
        return k
    for p in (ROOT / ".env", Path.home() / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.startswith("NVIDIA_API_KEY="):
                    return ln.split("=", 1)[1].strip()
    return ""


def parse_vol_spec(spec: str | None) -> set[int] | None:
    if not spec:
        return None
    vols: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            for v in range(int(a), int(b) + 1):
                if 1 <= v <= 55:
                    vols.add(v)
        else:
            v = int(part)
            if 1 <= v <= 55:
                vols.add(v)
    return vols or None


STOPWORDS_SHORT = {
    "не", "ни", "на", "по", "из", "за", "от", "до", "об", "со", "во", "ко",
    "же", "ли", "бы", "то", "но", "да", "он", "мы", "вы", "им", "их", "ее",
    "его", "они", "она", "оно", "что", "как", "при", "для", "или", "про",
    "без", "над", "под", "так", "уже", "еще", "все", "это", "тут", "там",
}


def is_quoted_phrase(query: str) -> bool:
    s = query.strip()
    return len(s) >= 3 and (
        (s.startswith('"') and s.endswith('"'))
        or (s.startswith("«") and s.endswith("»"))
    )


def build_exact_fts_query(query: str) -> str:
    words = [w for w in WORD_RE.findall(query.lower()) if len(w) >= 1]
    return ('"' + " ".join(words) + '"') if len(words) >= 2 else (f'"{words[0]}"' if words else "")


def build_fts_query(query: str, exact_phrase: bool = False) -> str:
    all_words = [w for w in WORD_RE.findall(query.lower()) if len(w) >= 2]
    if not all_words:
        return ""
    if exact_phrase or is_quoted_phrase(query):
        return build_exact_fts_query(query)

    content_words = [w for w in all_words if len(w) >= 4 or w not in STOPWORDS_SHORT]
    target_words = content_words if content_words else all_words

    terms = []
    for w in target_words:
        stem = w[:6] if len(w) >= 7 else (w[:5] if len(w) >= 6 else w)
        terms.append(f'"{stem}"*')

    phrase_clause = f'"{ " ".join(all_words) }"' if len(all_words) >= 2 else ""
    if len(terms) == 1:
        return f"{phrase_clause} OR {terms[0]}" if phrase_clause else terms[0]
    and_part = "(" + " AND ".join(terms) + ")"
    or_part = "(" + " OR ".join(terms) + ")"
    if phrase_clause:
        return f"{phrase_clause} OR {and_part} OR {or_part}"
    return f"{and_part} OR {or_part}"


def highlight_snippet(text: str, query: str, max_chars: int = 460) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    low = clean.lower().replace("ё", "е")
    all_q_words = [w.lower().replace("ё", "е") for w in WORD_RE.findall(query) if len(w) >= 1]
    q_words = [w for w in all_q_words if len(w) >= 3 and w not in STOPWORDS_SHORT] or [
        w for w in all_q_words if len(w) >= 2
    ]
    stems = [w[:5] for w in q_words]

    best_pos = 0
    phrase_str = " ".join(all_q_words)
    phrase_m = re.search(r"\b" + r"\W+".join(re.escape(w) for w in all_q_words) + r"\b", low) if len(all_q_words) >= 2 else None
    if phrase_m:
        best_pos = max(0, phrase_m.start() - 80)
    elif stems:
        for st in stems:
            idx = low.find(st)
            if idx != -1:
                best_pos = max(0, idx - 90)
                break

    if best_pos > 0:
        space_idx = clean.find(" ", best_pos)
        if 0 < space_idx < best_pos + 25:
            best_pos = space_idx + 1
    snippet = clean[best_pos:best_pos + max_chars]
    if best_pos > 0:
        snippet = "… " + snippet
    if best_pos + max_chars < len(clean):
        last_sp = snippet.rfind(" ")
        if last_sp > max_chars - 40:
            snippet = snippet[:last_sp]
        snippet = snippet + " …"

    if sys.stdout.isatty():
        if len(all_q_words) >= 2 and phrase_str:
            p_pat = re.compile(
                r"\b(" + r"[^\wа-яё]+".join(re.escape(w).replace("е", "[её]") for w in all_q_words) + r")\b",
                re.IGNORECASE,
            )
            if p_pat.search(snippet):
                return p_pat.sub(r"\033[1;33m\1\033[0m", snippet)
        if stems:
            pat = re.compile(
                r"\b(" + "|".join(re.escape(st).replace("е", "[её]") + r"[а-яёa-z0-9]*" for st in stems) + r")",
                re.IGNORECASE,
            )
            snippet = pat.sub(r"\033[1;33m\1\033[0m", snippet)
    return snippet


class LeninSearchEngine:
    def __init__(self, load_semantic: bool = True) -> None:
        if not DB_PATH.exists():
            raise FileNotFoundError(
                f"Индекс не найден: {DB_PATH}\nСначала выполните: .venv/bin/python tools/build_search_index.py"
            )
        self.con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        self.con.row_factory = sqlite3.Row
        meta = dict(self.con.execute("SELECT key, value FROM meta").fetchall())
        self.model_name = meta.get("model", "minishlab/potion-multilingual-128M")
        self.total_chunks = int(meta["total_chunks"])

        # Мгновенная загрузка лёгких массивов фильтрации из сжатого meta.json.gz (350 КБ вместо обхода 192 МБ SQLite)
        if META_GZ_PATH.exists():
            mdata = json.loads(gzip.decompress(META_GZ_PATH.read_bytes()).decode("utf-8"))
            self.chunk_vol = np.array(mdata["chunks"]["vol"], dtype=np.uint8)
            self.chunk_notes = np.array(mdata["chunks"]["notes"], dtype=np.uint8)
            works_list = mdata["works"]
            self.chunk_titles = [works_list[wid][3] for wid in mdata["chunks"]["work"]]
        else:
            rows = self.con.execute(
                "SELECT id, volume, is_notes, work_title FROM chunks ORDER BY id"
            ).fetchall()
            self.chunk_vol = np.array([r[1] for r in rows], dtype=np.uint8)
            self.chunk_notes = np.array([r[2] for r in rows], dtype=np.uint8)
            self.chunk_titles = [r[3] for r in rows]

        self.emb: np.ndarray | None = None
        self.nemo_emb: np.ndarray | None = None
        self.nv_key: str = _load_nvidia_key()
        self.tokenizer = None
        self.st_file = None
        self.st_slice = None
        if NEMO_EMB_PATH.exists():
            self.nemo_emb = np.load(NEMO_EMB_PATH, mmap_mode="r")
        if load_semantic:
            from huggingface_hub import hf_hub_download, try_to_load_from_cache
            from safetensors import safe_open
            from tokenizers import Tokenizer
            if not EMB_PATH.exists():
                raise FileNotFoundError(f"Матрица векторов не найдена: {EMB_PATH}")
            self.emb = np.load(EMB_PATH, mmap_mode="r")
            tok_path = try_to_load_from_cache(self.model_name, "tokenizer.json")
            st_path = try_to_load_from_cache(self.model_name, "model.safetensors")
            if not isinstance(tok_path, str):
                tok_path = hf_hub_download(self.model_name, "tokenizer.json")
            if not isinstance(st_path, str):
                st_path = hf_hub_download(self.model_name, "model.safetensors")
            self.tokenizer = Tokenizer.from_file(tok_path)
            self.st_file = safe_open(st_path, framework="np")
            self.st_slice = self.st_file.get_slice("embeddings")

    def _encode_nemo_query(self, query: str) -> np.ndarray:
        if self.nv_key:
            body = json.dumps({
                "input": [query],
                "model": NEMO_MODEL,
                "input_type": "query",
                "dimensions": 256,
                "encoding_format": "float",
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://integrate.api.nvidia.com/v1/embeddings",
                data=body,
                headers={"Authorization": f"Bearer {self.nv_key}", "Content-Type": "application/json"},
            )
            resp = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
            vec = np.array(resp["data"][0]["embedding"], dtype=np.float32)
        else:
            req = urllib.request.Request(
                NEMO_WORKER_URL,
                data=json.dumps({"q": query}).encode("utf-8"),
                headers={
                    "Origin": "https://givi5me.github.io",
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0",
                },
            )
            resp = json.loads(urllib.request.urlopen(req, timeout=25).read().decode("utf-8"))
            vec = np.array(resp["v"], dtype=np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    def _encode_query(self, query: str) -> np.ndarray:
        assert self.tokenizer is not None and self.st_slice is not None
        ids = [tid for tid in self.tokenizer.encode(query, add_special_tokens=False).ids if tid != 1]
        if not ids:
            return np.zeros(256, dtype=np.float32)
        rows = np.vstack([self.st_slice[tid:tid + 1] for tid in ids]).astype(np.float32)
        vec = rows.mean(axis=0)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else vec

    def _build_mask(
        self,
        vols: set[int] | None,
        with_notes: bool,
        work_substr: str | None,
    ) -> np.ndarray:
        mask = np.ones(self.total_chunks, dtype=bool)
        if not with_notes:
            mask &= self.chunk_notes == 0
        if vols:
            vol_mask = np.isin(self.chunk_vol, list(vols))
            mask &= vol_mask
        if work_substr:
            needle = work_substr.lower().replace("ё", "е")
            w_mask = np.fromiter(
                (needle in t.lower().replace("ё", "е") for t in self.chunk_titles),
                dtype=bool,
                count=self.total_chunks,
            )
            mask &= w_mask
        return mask

    def search(
        self,
        query: str,
        mode: str = "hybrid",
        top_k: int = 10,
        vols: set[int] | None = None,
        with_notes: bool = False,
        work_substr: str | None = None,
    ) -> tuple[list[dict], float]:
        t0 = time.perf_counter()
        mask = self._build_mask(vols, with_notes, work_substr)

        sem_ranks: dict[int, tuple[int, float]] = {}
        fts_ranks: dict[int, tuple[int, float]] = {}
        exact_ranks: dict[int, tuple[int, float]] = {}

        effective_mode = "exact" if (mode == "exact" or is_quoted_phrase(query)) else mode

        if effective_mode in ("exact", "fts", "hybrid", "deep"):
            ex_q = build_exact_fts_query(query)
            if ex_q:
                try:
                    ex_rows = self.con.execute(
                        "SELECT rowid AS id, -bm25(chunks_fts, 2.5, 1.0) AS score "
                        "FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY score DESC LIMIT 200",
                        (ex_q,),
                    ).fetchall()
                except sqlite3.OperationalError:
                    ex_rows = []
                epos = 0
                for r in ex_rows:
                    cid = int(r["id"])
                    if mask[cid]:
                        epos += 1
                        exact_ranks[cid] = (epos, float(r["score"]))

        if effective_mode in ("semantic", "hybrid", "nemo", "deep"):
            use_nemo = effective_mode in ("nemo", "deep")
            active_emb = self.nemo_emb if use_nemo else self.emb
            if active_emb is None:
                raise FileNotFoundError("Векторный индекс не найден для выбранного режима.")
            q_vec = self._encode_nemo_query(query) if use_nemo else self._encode_query(query)
            # Считаем косинусную близость блоками в float32 без аллокации полной копии матрицы
            scores = np.full(self.total_chunks, -2.0, dtype=np.float32)
            step = 8192
            for s in range(0, self.total_chunks, step):
                e = min(self.total_chunks, s + step)
                sub_mask = mask[s:e]
                if not np.any(sub_mask):
                    continue
                block = active_emb[s:e].astype(np.float32)
                dots = block @ q_vec
                dots[~sub_mask] = -2.0
                scores[s:e] = dots

            cand_n = min(max(top_k * 12, 150), int(np.sum(mask)))
            if cand_n > 0:
                top_idx = np.argpartition(scores, -cand_n)[-cand_n:]
                top_idx = top_idx[np.argsort(scores[top_idx])[::-1]]
                for rank_idx, cid in enumerate(top_idx):
                    sc = float(scores[cid])
                    if sc > -1.5:
                        sem_ranks[int(cid)] = (rank_idx + 1, sc)

        if effective_mode in ("fts", "hybrid", "deep"):
            fts_q = build_fts_query(query)
            if fts_q:
                sql = (
                    "SELECT rowid AS id, -bm25(chunks_fts, 2.5, 1.0) AS score "
                    "FROM chunks_fts WHERE chunks_fts MATCH ? "
                    "ORDER BY score DESC LIMIT ?"
                )
                cand_limit = max(top_k * 15, 250)
                try:
                    fts_rows = self.con.execute(sql, (fts_q, cand_limit)).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []
                r_pos = 0
                for r in fts_rows:
                    cid = int(r["id"])
                    if mask[cid]:
                        r_pos += 1
                        fts_ranks[cid] = (r_pos, float(r["score"]))

        # Слияние результатов
        scored_ids: list[tuple[float, int]] = []
        if effective_mode == "exact":
            scored_ids = [(sc, cid) for cid, (_, sc) in exact_ranks.items()]
        elif effective_mode in ("semantic", "nemo"):
            scored_ids = [(sc, cid) for cid, (_, sc) in sem_ranks.items()]
        elif effective_mode == "fts":
            all_lex = set(exact_ranks.keys()) | set(fts_ranks.keys())
            for cid in all_lex:
                sc = (exact_ranks[cid][1] + 100.0 if cid in exact_ranks else 0.0) + (
                    fts_ranks[cid][1] if cid in fts_ranks else 0.0
                )
                scored_ids.append((sc, cid))
        else:
            # Гибридный Reciprocal Rank Fusion (RRF) + приоритет точной фразы + бонус в заголовке
            rrf_k = 50.0
            q_stems = [
                w[:5] for w in WORD_RE.findall(query.lower().replace("ё", "е")) if len(w) >= 4
            ]
            all_cands = set(sem_ranks.keys()) | set(fts_ranks.keys()) | set(exact_ranks.keys())
            for cid in all_cands:
                rrf = 0.0
                if cid in exact_ranks:
                    e_rank, _ = exact_ranks[cid]
                    rrf += 2.5 / (10.0 + e_rank)
                if cid in sem_ranks:
                    s_rank, s_cos = sem_ranks[cid]
                    rrf += 1.15 / (rrf_k + s_rank) + max(0.0, s_cos) * 0.015
                if cid in fts_ranks:
                    f_rank, _ = fts_ranks[cid]
                    rrf += 0.95 / (rrf_k + f_rank)
                if q_stems:
                    t_low = self.chunk_titles[cid].lower().replace("ё", "е")
                    hits = sum(1 for st in q_stems if st in t_low)
                    if hits:
                        rrf += 0.004 * hits
                scored_ids.append((rrf, cid))

        scored_ids.sort(reverse=True)
        chosen = scored_ids[:top_k]
        if not chosen:
            return [], (time.perf_counter() - t0) * 1000.0

        placeholders = ",".join("?" for _ in chosen)
        id_list = [cid for _, cid in chosen]
        db_rows = {
            int(r["id"]): r
            for r in self.con.execute(
                f"SELECT * FROM chunks WHERE id IN ({placeholders})", id_list
            ).fetchall()
        }

        results: list[dict] = []
        for final_sc, cid in chosen:
            r = db_rows[cid]
            vol = int(r["volume"])
            results.append({
                "id": cid,
                "volume": vol,
                "page": int(r["page"]),
                "line_start": int(r["line_start"]),
                "line_end": int(r["line_end"]),
                "is_notes": bool(r["is_notes"]),
                "work_title": r["work_title"],
                "citation": f"В. И. Ленин. ПСС, 5-е изд., т. {vol}, с. {r['page']}",
                "file_ref": f"text/tom_{vol:02d}.txt:{r['line_start']}-{r['line_end']}",
                "score": round(final_sc, 5),
                "exact_match": cid in exact_ranks,
                "sem_cos": round(sem_ranks[cid][1], 4) if cid in sem_ranks else None,
                "fts_bm25": round(fts_ranks[cid][1], 3) if cid in fts_ranks else (
                    round(exact_ranks[cid][1], 3) if cid in exact_ranks else None
                ),
                "text": r["text"],
            })

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return results, elapsed_ms


def print_results(query: str, results: list[dict], elapsed_ms: float, mode: str) -> None:
    print(f"\nЗапрос: «{query}» | режим: {mode} | найдено: {len(results)} | {elapsed_ms:.1f} мс")
    print("─" * 88)
    if not results:
        print("Ничего не найдено по заданным условиям.")
        return
    for idx, r in enumerate(results, 1):
        badges = []
        if r.get("exact_match"):
            badges.append("точная фраза")
        if r["sem_cos"] is not None:
            badges.append(f"cos={r['sem_cos']:.3f}")
        if r["fts_bm25"] is not None:
            badges.append(f"bm25={r['fts_bm25']:.1f}")
        if r["is_notes"]:
            badges.append("примечания")
        b_str = f" [{', '.join(badges)}]" if badges else ""
        print(f"{idx}. {r['citation']}  ({r['file_ref']}){b_str}")
        print(f"   Работа: {r['work_title']}")
        print(f"   {highlight_snippet(r['text'], query)}")
        print()


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Семантический и полнотекстовый поиск по 55 томам ПСС В. И. Ленина"
    )
    ap.add_argument("query", nargs="*", help="Поисковый запрос (по смыслу или цитате)")
    ap.add_argument(
        "-m", "--mode", choices=["deep", "nemo", "hybrid", "semantic", "fts", "exact"], default="deep",
        help="Режим: deep (Nemotron 3.5 + FTS5 + фраза, по умолчанию), nemo (только Nemotron 3.5), hybrid (локальный офлайн), semantic, fts, exact"
    )
    ap.add_argument("-k", "--top", type=int, default=10, help="Число результатов (по умолчанию 10)")
    ap.add_argument("--vol", type=str, default=None, help="Фильтр томов, напр. '33' или '31-35' или '1,2,33'")
    ap.add_argument("--work", type=str, default=None, help="Фильтр по подстроке в названии работы")
    ap.add_argument("--with-notes", action="store_true", help="Включить примечания и указатели")
    ap.add_argument("--json", action="store_true", help="Вывести результаты в формате JSON")
    ap.add_argument("-i", "--interactive", action="store_true", help="Интерактивный режим поиска")
    args = ap.parse_args()

    vols = parse_vol_spec(args.vol)
    # Если индекс Nemotron не собран или нет сети, мягко переключаем deep -> hybrid
    effective_start_mode = args.mode
    if effective_start_mode in ("deep", "nemo") and not NEMO_EMB_PATH.exists():
        effective_start_mode = "hybrid" if effective_start_mode == "deep" else "semantic"
    engine = LeninSearchEngine(load_semantic=(effective_start_mode in ("hybrid", "semantic")))

    if args.interactive or not args.query:
        print(
            f"Интерактивный поиск по 55 томам ПССЛ ({engine.total_chunks:,} фрагментов, режим={effective_start_mode}).\n"
            "Введите запрос или :q для выхода."
        )
        while True:
            try:
                q = input("\nпоиск> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not q or q in (":q", "exit", "quit"):
                break
            res, ms = engine.search(
                q, mode=effective_start_mode, top_k=args.top,
                vols=vols, with_notes=args.with_notes, work_substr=args.work,
            )
            print_results(q, res, ms, effective_start_mode)
        return 0

    query_str = " ".join(args.query).strip()
    res, ms = engine.search(
        query_str, mode=effective_start_mode, top_k=args.top,
        vols=vols, with_notes=args.with_notes, work_substr=args.work,
    )
    if args.json:
        print(json.dumps({"query": query_str, "mode": effective_start_mode, "elapsed_ms": round(ms, 2), "results": res},
                         ensure_ascii=False, indent=2))
    else:
        print_results(query_str, res, ms, effective_start_mode)
    return 0


if __name__ == "__main__":
    sys.exit(main())
