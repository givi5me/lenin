#!/usr/bin/env python3
"""Проверка «ТАБЛИЦЫ СООТВЕТСТВИЯ ТОМОВ И СТРАНИЦ 4 И 5 ИЗДАНИЙ».

Для каждой строки таблицы берётся точный текст страницы 4-го издания
(файлы томов размечены разрывами страниц — символ \\x0c) и текст
страниц 5-го издания, указанных в таблице, и ищется совпадение:
если ссылка верна, текст 4-го издания должен встретиться на
страницах 5-го.

Результат: compare/tablica_4_5_check.md
"""
from __future__ import annotations

import glob
import random
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
WORD_RE = re.compile(r"[0-9a-zа-яё]+")
_CACHE: dict[str, object] = {}


def words_of(text: str) -> list[str]:
    return WORD_RE.findall(text.lower().replace("ё", "е"))


# ---------------------------------------------------------------- 4-е издание
def _upper_ratio(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    return (sum(1 for c in letters if c.isupper()) / len(letters)) if letters else 0.0


def ed4_pages(vol: int) -> dict[int, list[str]]:
    """Точная карта «номер печатной страницы -> слова страницы» с восстановлением пропусков OCR."""
    key = f"ed4:{vol}"
    if key in _CACHE:
        return _CACHE[key]  # type: ignore[return-value]
    p = ROOT / "text" / "izdanie_4" / f"tom_{vol:02d}.txt"
    out: dict[int, list[str]] = {}
    if not p.exists():
        _CACHE[key] = out
        return out
    txt = p.read_text(encoding="utf-8", errors="replace")
    chunks = txt.split("\x0c")
    chunk_words: list[list[str]] = []
    anchors: list[tuple[int, int]] = []
    for idx, chunk in enumerate(chunks):
        lines = chunk.split("\n")
        num = None
        body = lines
        for k, line in enumerate(lines[:6]):
            s = line.strip()
            if not s:
                continue
            if s.isdigit() and 1 <= int(s) <= 700:
                num = int(s)
                body = lines[:k] + lines[k + 1:]
                break
            if len(s) <= 80 and ("ЛЕНИН" in s.upper() or _upper_ratio(s) >= 0.5):
                m = re.match(r"^\s*(\d{1,3})\b|\b(\d{1,3})\s*$", s)
                if m:
                    cand = int(m.group(1) or m.group(2))
                    if 1 <= cand <= 700:
                        num = cand
                        body = lines[:k] + lines[k + 1:]
                        break
        chunk_words.append(words_of("\n".join(body)))
        if num is not None:
            anchors.append((idx, num))

    if anchors:
        n_anc = len(anchors)
        dp_len = [1] * n_anc
        dp_prev = [-1] * n_anc
        for j in range(n_anc):
            ij, pj = anchors[j]
            for i in range(j):
                ii, pi = anchors[i]
                di = ij - ii
                dn = pj - pi
                if 0 < dn <= di + 3 and dn >= di - 4:
                    if dp_len[i] + 1 > dp_len[j]:
                        dp_len[j] = dp_len[i] + 1
                        dp_prev[j] = i
        best_j = max(range(n_anc), key=lambda k: dp_len[k])
        chain: list[tuple[int, int]] = []
        while best_j != -1:
            chain.append(anchors[best_j])
            best_j = dp_prev[best_j]
        chain.reverse()

        for idx, num in chain:
            if num not in out:
                out[num] = chunk_words[idx]
        for (i1, p1), (i2, p2) in zip(chain, chain[1:]):
            if (i2 - i1) == (p2 - p1):
                for k in range(1, i2 - i1):
                    pg = p1 + k
                    if pg not in out:
                        out[pg] = chunk_words[i1 + k]
        i0, p0 = chain[0]
        for k in range(1, 6):
            if i0 - k >= 0 and p0 - k >= 1 and (p0 - k) not in out:
                out[p0 - k] = chunk_words[i0 - k]
        il, pl = chain[-1]
        for k in range(1, 6):
            if il + k < len(chunks) and (pl + k) not in out:
                out[pl + k] = chunk_words[il + k]

    _CACHE[key] = out
    return out


# ---------------------------------------------------------------- 5-е издание
# В text/tom_XX.txt (переflow-текст сканов 5-го издания) номер
# печатной страницы стоит отдельной строкой и повторяется на каждой
# странице; текст страницы N — между первым вхождением N и первым
# вхождением N+1.
MARK_RE = re.compile(r"^\s*(\d{1,3})\s*$")
LENIN_HEAD_RE = re.compile(r"^\s*В\.\s*И\.\s*ЛЕНИН\s*$")


def _next_nonempty(lines: list[str], idx: int, count: int = 3) -> list[str]:
    out = []
    for ln in lines[idx + 1:idx + 12]:
        s = ln.strip()
        if s:
            out.append(s)
            if len(out) >= count:
                break
    return out


def ed5_pages(vol: int) -> dict[int, list[str]]:
    """Карта «номер печатной страницы -> слова» по маркерам страниц.

    В томах писем (46—55) номера писем тоже стоят отдельной строкой, поэтому
    опираемся на чётные страницы с колонтитулом «В. И. ЛЕНИН», а промежуточные
    нечётные страницы подбираем строго внутри интервала между ними.
    """
    key = f"ed5:{vol}"
    if key in _CACHE:
        return _CACHE[key]  # type: ignore[return-value]
    out: dict[int, list[str]] = {}
    p = ROOT / "text" / f"tom_{vol:02d}.txt"
    if p.exists():
        lines = p.read_text(encoding="utf-8", errors="replace").split("\n")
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

            selected: list[tuple[int, int]] = []
            # страницы до первого подтверждённого якоря
            prev_lim = chain[0][0]
            leading: list[tuple[int, int]] = []
            for n in range(chain[0][1] - 1, 0, -1):
                cands = [(i, u) for i, m, _, u in all_marks
                         if i < prev_lim and m == n]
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
                    cands = [(i, u) for i, m, _, u in all_marks
                             if prev_idx < i < l2 and m == n]
                    if cands:
                        ucands = [c for c in cands if c[1]]
                        chosen = (ucands[0] if ucands else cands[0])[0]
                        selected.append((chosen, n))
                        prev_idx = chosen

            # страницы после последнего подтверждённого якоря
            prev_idx, last_p = chain[-1]
            for n in range(last_p + 1, last_p + 40):
                cands = [(i, u) for i, m, _, u in all_marks
                         if i > prev_idx and m == n]
                if cands:
                    ucands = [c for c in cands if c[1]]
                    chosen = (ucands[0] if ucands else cands[0])[0]
                    selected.append((chosen, n))
                    prev_idx = chosen

            for k, (start, n) in enumerate(selected):
                end = selected[k + 1][0] if k + 1 < len(selected) else len(lines)
                if n not in out:
                    out[n] = words_of("\n".join(lines[start:end]))
            _CACHE[key] = out
            return out

        first: dict[int, int] = {}
        for i, n, _, _ in all_marks:
            if n not in first:
                first[n] = i
        pages = sorted(first)
        for k, n in enumerate(pages):
            start = first[n]
            end = first[pages[k + 1]] if k + 1 < len(pages) else len(lines)
            out[n] = words_of("\n".join(lines[start:end]))
        _CACHE[key] = out
        return out
    # запасной вариант: сырой OCR, где номер страницы стоит в начале полосы
    files = sorted(glob.glob(str(ROOT / "raw" / "pss5_ocr" / f"{vol:02d}" / "*_djvu.txt")))
    if not files:
        _CACHE[key] = out
        return out
    lines = Path(files[0]).read_text(encoding="utf-8", errors="replace").split("\n")
    marks: list[tuple[int, int]] = []
    last = 0
    for i, line in enumerate(lines):
        m = MARK_RE.match(line)
        if not m:
            continue
        n = int(m.group(1))
        if n > last:          # номера страниц возрастают — шум отбрасываем
            marks.append((i, n))
            last = n
    for k, (i, n) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        if n not in out:
            out[n] = words_of("\n".join(lines[i + 1:end]))
    _CACHE[key] = out
    return out


def ed5_range(vol: int, p1: int, p2: int) -> list[str]:
    """Слова страниц 5-го издания с p1 по p2 включительно."""
    pages = ed5_pages(vol)
    if not pages:
        return []
    have = sorted(pages)
    if p1 not in pages:
        lower = [p for p in have if p < p1]
        start = lower[-1] if lower else have[0]
    else:
        start = p1
    idx = have.index(start)
    words: list[str] = []
    for p in have[idx:]:
        if p > p2:
            break
        words.extend(pages[p])
    return words


# ------------------------------------------------------------------ сравнение
def best_ratio(frag: list[str], text: list[str], w: int = 30) -> float:
    """Наибольшее сходство фрагмента с любым окном текста.

    Считаются две меры: по словам (жёсткая, но однозначная) и по
    символам (прощает ошибки OCR 4-го издания).  Берётся максимум.
    """
    if not frag or not text:
        return 0.0
    frag = frag[:w]
    best = 0.0
    step = max(1, w // 4)
    frag_set = set(frag)
    min_ov = max(1, int(0.20 * len(frag_set)))
    scored: list[tuple[int, float, list[str]]] = []
    for start in range(0, max(1, len(text) - w + 1), step):
        win = text[start:start + w]
        r = SequenceMatcher(None, frag, win, autojunk=False).ratio()
        if r > best:
            best = r
            if best >= 0.95:
                return best
        ov = len(frag_set & set(win))
        scored.append((ov, r, win))
    if best < 0.90 and scored:
        cands = [t for t in scored if t[1] >= 0.20 or t[0] >= min_ov]
        if not cands:
            scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
            cands = scored[:5]
        f = " ".join(frag)
        for _, _, win in cands:
            t = " ".join(win)
            r = SequenceMatcher(None, f, t, autojunk=False).ratio()
            if r > best:
                best = r
                if best >= 0.95:
                    break
    return best


def page_best_ratio(page: list[str], target: list[str], w: int = 30) -> float:
    """Лучшее совпадение любого окна страницы 4-го издания с текстом
    5-го издания.

    Одна страница 4-го издания может содержать конец одного
    произведения и начало другого, поэтому ищем совпадение не только
    в начале страницы.
    """
    if not page or not target:
        return 0.0
    best = 0.0
    starts = range(0, max(1, len(page) - w + 1), 8)
    for s in starts:
        frag = page[s:s + w]
        if len(frag) < w // 2:
            break
        r = best_ratio(frag, target, w)
        if r > best:
            best = r
            if best >= 0.95:
                return best
    return best


def repair_page_str(s: str) -> str:
    """Исправляет сбои OCR внутри номеров страниц (только рядом с цифрами)."""
    out = re.sub(r"(?<=\d)[Gб](?=\d|$|\D)", "6", s)
    out = re.sub(r"(?<=\d)[OОо](?=\d|$|\D)", "0", out)
    out = re.sub(r"(?<=\d)[S](?=\d|$|\D)", "5", out)
    out = re.sub(r"(?<=\d)[З](?=\d|$|\D)", "3", out)
    out = re.sub(r"(?<=\d)[lI](?=\d|$|\D)", "1", out)
    return out


def main() -> int:
    tsv = CMP / "tablica_4_5.tsv"
    if not tsv.exists():
        print("нет таблицы")
        return 1
    rows = []
    for line in tsv.read_text(encoding="utf-8").split("\n")[1:]:
        p = line.split("\t")
        if len(p) < 6 or not p[0] or not p[1] or not p[2] or not p[3]:
            continue
        rows.append(p)
    random.seed(20261118)
    sample = random.sample(rows, min(150, len(rows)))
    ok = bad = skip = 0
    tab = 0          # страницы с таблицами — по фрагменту не проверяются
    reasons: dict[str, int] = {}
    md = ["# Проверка таблицы соответствия томов и страниц 4 и 5 изданий\n",
          "Для каждой взятой строки таблицы ищется совпадение текста 4-го",
          "издания на указанной странице в тексте 5-го издания на указанной",
          "странице (и следующих).  Сходство выше 0.55 означает, что ссылка",
          "верна.\n"]
    details = []
    for r in sample:
        v4, p4, v5, p5 = int(r[0]), r[1], int(r[2]), r[3]
        rp4 = repair_page_str(p4)
        rp5 = repair_page_str(p5)
        nums4 = [int(x) for x in re.findall(r"\d+", rp4)] if not re.search(r"\d[а-яa-z]|[а-яa-z]\d", rp4, re.I) else []
        nums5 = [int(x) for x in re.findall(r"\d+", rp5)] if not re.search(r"\d[а-яa-z]|[а-яa-z]\d", rp5, re.I) else []
        if not nums4 or not nums5:
            skip += 1
            reasons["не разобраны номера страниц"] = \
                reasons.get("не разобраны номера страниц", 0) + 1
            continue
        pages4 = ed4_pages(v4)
        if nums4[0] not in pages4:
            skip += 1
            reasons["страница 4-го изд. не найдена в карте"] = \
                reasons.get("страница 4-го изд. не найдена в карте", 0) + 1
            continue
        w4 = pages4[nums4[0]]
        w5 = ed5_range(v5, nums5[0], nums5[-1] if len(nums5) > 1 else nums5[0] + 1)
        if not w4 or not w5:
            skip += 1
            reasons["нет текста страницы в одном из изданий"] = \
                reasons.get("нет текста страницы в одном из изданий", 0) + 1
            continue
        # фрагмент 4-го издания ищем в тексте 5-го
        frag = w4[1:31] if len(w4) > 2 else w4
        letters = sum(1 for w in frag if any(c.isalpha() for c in w))
        if letters < 0.5 * max(1, len(frag)):
            tab += 1          # страница состоит из таблицы/цифр
            continue
        sc = page_best_ratio(w4, w5)
        good = sc >= 0.55
        ok += good
        bad += (not good)
        details.append((good, v4, p4, v5, p5, round(sc, 3),
                        " ".join(frag[:16]), " ".join(w5[:16])))
    details.sort(key=lambda t: t[5])
    md.append(f"\nИтог: ссылка подтвердилась {ok}, не подтвердилась {bad}, "
              f"пропущено {skip}, таблиц (по фрагменту не проверяются) {tab} "
              f"(из {len(sample)} строк).\n")
    if reasons:
        md.append("Причины пропусков: " +
                  "; ".join(f"{k} — {v}" for k, v in sorted(reasons.items(),
                                                           key=lambda kv: -kv[1])) + ".\n")
    md.append("\n| 4-е изд. | стр. | 5-е изд. | стр. | сходство | "
              "фрагмент 4-го | начало 5-го |\n")
    md.append("|---|---|---|---|---:|---|---|")
    for good, v4, p4, v5, p5, sc, s4, s5 in details:
        md.append(f"| {v4} | {p4} | {v5} | {p5} | {sc} | {s4[:70]} | {s5[:70]} |")
    (CMP / "tablica_4_5_check.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"подтвердилось {ok}, не подтвердилось {bad}, пропущено {skip}, "
          f"таблиц {tab} из {len(sample)}")
    print(f"  -> {CMP / 'tablica_4_5_check.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
