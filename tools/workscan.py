#!/usr/bin/env python3
"""Поиск произведений в корпусе текстов по «мягкому» совпадению заголовков.

Заголовок в печатном томе может быть разорван колонтитулом или разбит на
строки, поэтому обычный поиск подстроки ненадёжен.  Здесь заголовок ищется
как *подпоследовательность* слов в окне из N соседних слов: между словами
заголовка допускается до `window` лишних слов (колонтитул, номер страницы,
номер примечания и т.п.).

Использование:
    python3 -I tools/workscan.py --corpus text/tom_*.txt --titles titles.txt
    python3 -I tools/workscan.py --corpus 'raw/pss5_ocr/*/*.txt' --titles titles.txt
"""
from __future__ import annotations

import argparse
import glob
import re
import sys
from pathlib import Path

WORD_RE = re.compile(r"[0-9a-zа-яё]+")


def tokenize(text: str) -> list[str]:
    return WORD_RE.findall(text.lower().replace("ё", "е"))


def find_subs(tokens: list[str], title_tokens: list[str], window: int) -> list[int]:
    """Позиции слов заголовка, найденных как подпоследовательность в окне."""
    hits: list[int] = []
    m = len(title_tokens)
    if m == 0:
        return hits
    start = 0
    # индекс слов заголовка по первому слову
    while start < len(tokens):
        if tokens[start] != title_tokens[0]:
            start += 1
            continue
        # жадное сопоставление остальных
        t = 1
        i = start
        limit = start + window + m
        while t < m and i + 1 < len(tokens) and i < limit:
            i += 1
            if tokens[i] == title_tokens[t]:
                t += 1
        if t == m:
            hits.append(start)
            start = i + 1
        else:
            start += 1
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus", required=True,
                    help="шаблон путей (glob) или каталог с *.txt")
    ap.add_argument("--titles", required=True,
                    help="файл с заголовками (по одному в строке)")
    ap.add_argument("--window", type=int, default=12,
                    help="сколько лишних слов допускается между словами")
    ap.add_argument("--min-frac", type=float, default=1.0,
                    help="доля слов заголовка, которая должна совпасть")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    files: list[str] = []
    for part in args.corpus.split(";"):
        part = part.strip()
        if not part:
            continue
        if Path(part).is_dir():
            files.extend(sorted(glob.glob(f"{part}/*.txt")))
        else:
            files.extend(sorted(glob.glob(part)))
    if not files:
        print("не найдено файлов корпуса", file=sys.stderr)
        return 1

    titles = [t.strip() for t in
              Path(args.titles).read_text(encoding="utf-8").split("\n")
              if t.strip() and not t.startswith("#")]
    # уникальные заголовки
    seen: dict[str, str] = {}
    for t in titles:
        seen.setdefault(t.lower(), t)
    titles = list(seen.values())

    corpus_tokens: list[tuple[str, list[str]]] = []
    for f in files:
        text = Path(f).read_text(encoding="utf-8", errors="replace")
        corpus_tokens.append((f, tokenize(text)))
    total_tokens = sum(len(t) for _, t in corpus_tokens)
    print(f"  корпус: {len(files)} файлов, {total_tokens:,} слов", flush=True)

    results: dict[str, list[str]] = {}
    for title in titles:
        tt = tokenize(title)
        if not tt:
            continue
        need = max(1, int(len(tt) * args.min_frac))
        found: list[str] = []
        for f, toks in corpus_tokens:
            # быстрый фильтр: есть ли все ключевые слова
            if any(w not in set(toks) for w in tt[:2]):
                continue
            hits = find_subs(toks, tt, args.window)
            if len(hits) >= 1:
                found.append(Path(f).stem[:48])
        results[title] = found
        mark = "ЕСТЬ" if found else "нет "
        print(f"  {mark} {title[:70]:72} {len(found)}", flush=True)

    if args.out:
        Path(args.out).write_text(
            "\n".join(f"{t}\t{';'.join(results.get(t, []))}" for t in titles) + "\n",
            encoding="utf-8")
        print(f"\n  -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
