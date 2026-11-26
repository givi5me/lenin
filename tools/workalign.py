#!/usr/bin/env python3
"""Выравнивание текста одного произведения между изданиями по якорям.

Идея: главы внутри произведения различаются между изданиями, а текст — нет.
Поэтому положение произведения в раннем издании определяется не по заголовку,
а по «якорям» — коротким отрезкам текста, взятым из 5-го издания.

Алгоритм:
1. Текст тома очищается от колонтитулов, номеров страниц и служебных строк.
2. В 5-м издании находится начало основного текста (после заголовка главы).
3. Из основного текста 5-го издания с шагом STEP слов берутся якоря
   (по ANCHOR_SIZE слов каждый).
4. Каждый якорь ищется в тексте раннего издания: триграмма ищется через
   индекс, затем проверяется выравнивание по всему якорю (допускаются
   вставленные колонтитулы и разрывы слов).
5. Последовательность найденных якорей даёт попарное соответствие
   фрагментов текста; низкое сходство фрагмента означает редакционную
   правку, отсутствие якоря — возможное исключение текста.

Результат даёт количественную карту правок между изданиями.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")

# ---------------------------------------------------------------------------
# регулярки
# ---------------------------------------------------------------------------

WORD_RE = re.compile(r"[0-9a-zа-яё]+")
HYPHEN_BREAK = re.compile(r"(\w)[-­¬]\s*\n\s*(\w)")
PAGE_ONLY = re.compile(r"^[\s.·—–\-–|]*(\d{1,5}|[IVXLC]{1,6})[\s.·—–\-–|]*$", re.IGNORECASE)
CHAPTER_RE = re.compile(r"^\s*ГЛАВА\s*[IVXLC0-9I]{1,6}\b", re.IGNORECASE)
CHAPTER_RE2 = re.compile(r"ГЛАВА\s+[IVXLC]", re.IGNORECASE)
NOTES_RE = re.compile(
    r"^\s*(ПРИМЕЧАНИЯ|ПРИМЕЧАНИЕ|ПРИМЕЧАНИЯ\s+И\s+ССЫЛКИ|ПРИМЕЧАНИЯ\s+К\s+|"
    r"ПРИМЕЧАНИЯ\s+И\s+РЕДАКЦИОННЫЕ|К\s+ПРОИЗВЕДЕНИЮ|ПОДСТРОЧНЫЕ\s+ПРИМЕЧАНИЯ)",
    re.IGNORECASE)
AUTHOR_RE = re.compile(r"^\s*(В\.\s*И\.\s*ЛЕНИН|Н\.\s*ЛЕНИН|ЛЕНИН)\s*$", re.IGNORECASE)

FURNITURE = re.compile(
    r"^(СОБРАНИЕ\s+СОЧИНЕНИЙ|СОЧИНЕНИЯ|СОЧИНЕНИЙ|ТОМ|Т\.\s*\d|ПРОЛЕТАРИИ|"
    r"ПРЕДИСЛОВИЕ|ПРИМЕЧАНIЯ|СОДЕРЖАНИЕ|ОГЛАВЛЕНИЕ|УКАЗАТЕЛЬ|"
    r"ИЗДАНИЕ\s+(ПЕРВОЕ|ВТОРОЕ|ТРЕТЬЕ|ЧЕТВЕРТОЕ|ПЯТОЕ)|МОСКВА|ЛЕНИНГРАД|"
    r"ГОСУДАРСТВЕННОЕ\s+ИЗДАТЕЛЬСТВО|ПОЛИТИЧЕСКОЙ\s+ЛИТЕРАТУРЫ|"
    r"ЦЕНТРАЛЬНЫЙ\s+КОМИТЕТ|ПАРТИЙНОЕ\s+ИЗДАТЕЛЬСТВО|РАБОЧЕЕ\s+ИЗДАТЕЛЬСТВО|"
    r"ИНСТИТУТ\s+МАРКСА)",
    re.IGNORECASE)

CAPTION_META_RE = re.compile(
    r"^\s*(Обложка|Первая\s+страница|Титульный\s+лист|Страница\s+рукописи|"
    r"Автограф|Фотография|Портрет|Уменьшено|Напечатано|Впервые\s+напечатано|"
    r"Печатается|Написано|Подпись\s*:|См\.\s+Сочинения)\b",
    re.IGNORECASE,
)


def _norm_key(s: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", s.lower().replace("ё", "е"))


def _letters_ratio_upper(s: str) -> float:
    letters = [c for c in s if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if c.isupper()) / len(letters)


# ---------------------------------------------------------------------------
# нечёткое сравнение слов
#
# Ранние издания — это распознанные сканы, поэтому одни и те же слова
# в разных изданиях отличаются ошибками OCR («революпионных» вместо
# «революционных», разрывы слов). Обычное сравнение по равенству слов
# даёт почти нулевую схожесть, поэтому слова сравниваются по буквам.
# ---------------------------------------------------------------------------

WORD_SIM_MIN = 0.72
_pair_cache: dict[tuple[str, str], float] = {}


def pair_score(x: str, y: str) -> float:
    """Оценка совпадения двух слов 0..1 (0 — разные слова)."""
    if x == y:
        return 1.0
    if len(x) < 3 or len(y) < 3:
        return 0.0
    key = (x, y)
    v = _pair_cache.get(key)
    if v is None:
        if abs(len(x) - len(y)) > max(2, int(0.34 * max(len(x), len(y)))):
            v = 0.0
        else:
            v = SequenceMatcher(None, x, y, autojunk=False).ratio()
            if v < WORD_SIM_MIN:
                v = 0.0
        _pair_cache[key] = v
    return v


def anchor_match_score(anchor: list[str], window: list[str],
                       gap_anchor: float = -0.25) -> float:
    """Насколько якорь (anchor) совпадает с началом окна (window), 0..1.

    Слова окна, не попавшие в якорь, пропускаются бесплатно (колонтитулы,
    номера страниц); непокрытая часть якоря штрафуется.
    """
    n, m = len(anchor), len(window)
    if n == 0:
        return 0.0
    dp = [0.0] * (m + 1)
    for i in range(1, n + 1):
        ai = anchor[i - 1]
        new = [0.0] * (m + 1)
        best_all = dp[0] + gap_anchor
        for j in range(1, m + 1):
            # пропустить слово якоря
            skip_a = dp[j] + gap_anchor
            # сопоставить с текущим словом окна
            match = dp[j - 1] + pair_score(ai, window[j - 1])
            # пропустить слово окна (бесплатно)
            skip_b = new[j - 1]
            v = match
            if skip_a > v:
                v = skip_a
            if skip_b > v:
                v = skip_b
            new[j] = v
        # первый столбец: якорь не сопоставлен ни с чем
        new[0] = dp[0] + gap_anchor
        best_all = max(best_all, new[m])
        dp = new
    return max(0.0, min(1.0, dp[m] / n))


def fuzzy_align(a: list[str], b: list[str], gap: float = -0.05) -> tuple[float, list]:
    """Выравнивание двух списков слов по нечёткому совпадению.

    Возвращает (оценка 0..1, список расхождений).
    """
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return 0.0, [{"a": " ".join(a), "b": " ".join(b)}]
    dp = [[0.0] * (m + 1) for _ in range(n + 1)]
    back = [[0] * (m + 1) for _ in range(n + 1)]   # 1 — по диагонали, 2 — пропуск в a
    for i in range(1, n + 1):
        dp[i][0] = dp[i - 1][0] + gap
        back[i][0] = 2
    for j in range(1, m + 1):
        dp[0][j] = dp[0][j - 1] + gap
        back[0][j] = 3
    for i in range(1, n + 1):
        ai = a[i - 1]
        row = dp[i]
        prow = dp[i - 1]
        brow = back[i]
        for j in range(1, m + 1):
            d = prow[j - 1] + pair_score(ai, b[j - 1])
            g1 = prow[j] + gap
            g2 = row[j - 1] + gap
            best = d
            src = 1
            if g1 > best:
                best, src = g1, 2
            if g2 > best:
                best, src = g2, 3
            row[j] = best
            brow[j] = src
    # обратный ход: собираем операции
    ops: list[tuple[str, int, int, int, int]] = []
    i, j = n, m
    while i > 0 or j > 0:
        src = back[i][j]
        if src == 1 and i > 0 and j > 0:
            s = pair_score(a[i - 1], b[j - 1])
            ops.append(("eq" if s >= 0.999 else "diff", i - 1, i, j - 1, j))
            i -= 1
            j -= 1
        elif src == 2 and i > 0:
            ops.append(("del", i - 1, i, j, j))
            i -= 1
        else:
            ops.append(("ins", i, i, j - 1, j))
            j -= 1
    ops.reverse()
    # объединяем подряд идущие различия в группы
    diffs: list[dict] = []
    k = 0
    ctx = 8
    while k < len(ops):
        tag, i1, i2, j1, j2 = ops[k]
        if tag == "eq":
            k += 1
            continue
        gi1, gi2, gj1, gj2 = i1, i2, j1, j2
        k += 1
        while k < len(ops) and ops[k][0] != "eq":
            _, a1, a2, b1, b2 = ops[k]
            gi1 = min(gi1, a1)
            gi2 = max(gi2, a2)
            gj1 = min(gj1, b1)
            gj2 = max(gj2, b2)
            k += 1
        diffs.append({
            "a": " ".join(a[gi1:gi2]),
            "b": " ".join(b[gj1:gj2]),
            "a_ctx": " ".join(a[max(0, gi1 - ctx):gi1]),
            "b_ctx": " ".join(b[max(0, gj1 - ctx):gj1]),
            "a_after": " ".join(a[gi2:gi2 + ctx]),
            "b_after": " ".join(b[gj2:gj2 + ctx]),
            "a_len": gi2 - gi1,
            "b_len": gj2 - gj1,
        })
    score = dp[n][m] / max(n, m)
    return max(0.0, min(1.0, score)), diffs


# ---------------------------------------------------------------------------
# том
# ---------------------------------------------------------------------------

@dataclass
class Volume:
    """Текст одного тома с очищенными колонтитулами."""

    path: Path
    label: str
    raw_lines: list[str] = field(default_factory=list)
    clean_lines: list[tuple[int, str]] = field(default_factory=list)  # (номер строки, текст)
    words: list[str] = field(default_factory=list)
    word_line: list[int] = field(default_factory=list)
    index: dict = field(default_factory=dict)
    windex: dict = field(default_factory=dict)   # редкие слова -> позиции

    # -- загрузка -----------------------------------------------------------
    @classmethod
    def load(cls, path: Path, label: str = "") -> "Volume":
        v = cls(path=path, label=label or path.stem)
        v.raw_lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        v._clean()
        v._build_stream()
        return v

    # -- очистка ------------------------------------------------------------
    def _clean(self) -> None:
        lines = self.raw_lines
        # сколько раз встречается каждая строка (для колонтитулов)
        freq: dict[str, int] = {}
        for raw in lines:
            s = raw.strip()
            if s:
                k = _norm_key(s)
                if k:
                    freq[k] = freq.get(k, 0) + 1

        for i, raw in enumerate(lines):
            s = raw.strip()
            if not s:
                continue
            if PAGE_ONLY.match(s):
                continue                       # номер страницы
            if AUTHOR_RE.match(s):
                continue                       # колонтитул «В. И. ЛЕНИН»
            if FURNITURE.match(s):
                continue
            k = _norm_key(s)
            if freq.get(k, 0) >= 3 and _letters_ratio_upper(s) > 0.6:
                continue                       # повторяющийся колонтитул
            # обрыв слова на границе строки: склеим при построении потока
            self.clean_lines.append((i + 1, s))

    def _build_stream(self) -> None:
        words: list[str] = []
        wline: list[int] = []
        join_next = False
        for lineno, s in self.clean_lines:
            toks = WORD_RE.findall(s.lower().replace("ё", "е"))
            # слово, разорванное переносом на следующей строке
            if join_next and toks and words:
                words[-1] = words[-1] + toks[0]
                wline[-1] = lineno
                toks = toks[1:]
            for t in toks:
                words.append(t)
                wline.append(lineno)
            join_next = bool(re.search(r"[-¬­‐‑–—]\s*$", s))
        self.words = words
        self.word_line = wline
        self.index = {}
        for i in range(len(words) - 2):
            self.index.setdefault((words[i], words[i + 1], words[i + 2]), []).append(i)
        # индекс по длинным словам — запасной путь поиска, когда первые
        # слова якоря искажены OCR и точная триграмма не находится
        self.windex = {}
        for i, w in enumerate(words):
            if len(w) >= 6:
                self.windex.setdefault(w, []).append(i)

    # -- поиск --------------------------------------------------------------
    def probe(self, anchor: list[str]) -> bool:
        """Быстрая проверка «якорь встречается в томе» без подсчёта качества.

        Используется при обходе всех томов: полное выравнивание дорого,
        а для выбора «домашнего» тома достаточно знать, есть ли якорь.
        Проверка строится на редких триграммах (три длинных слова) —
        они почти не встречаются в посторонних томах, в отличие от
        первых трёх слов якоря, которые часто состоят из одних
        служебных слов.
        """
        n = len(anchor)
        if n < 3:
            return False
        rare = []
        for i in range(n - 2):
            a, b, c = anchor[i], anchor[i + 1], anchor[i + 2]
            if min(len(a), len(b), len(c)) >= 6:
                rare.append((a, b, c))
        if rare:
            hits = sum(1 for t in rare if t in self.index)
            if hits >= max(1, len(rare) // 3):
                return True
        # запасной путь: два самых редких длинных слова рядом
        cand = sorted((len(self.windex.get(w, ())), w)
                      for w in set(anchor)
                      if len(w) >= 6 and w in self.windex)
        if len(cand) >= 2:
            p1 = self.windex[cand[0][1]][:20]
            p2 = self.windex[cand[1][1]][:20]
            for a in p1:
                for b in p2:
                    if abs(a - b) <= 40:
                        return True
        return False

    def locate(self, anchor: list[str], min_ratio: float = 0.55,
               span_mult: float = 4.0, after: int = -1,
               before: int | None = None) -> tuple[int, float] | None:
        """Ищет якорь (список слов) в потоке слов тома.

        after — искать только начиная с этой позиции (для монотонного
        выравнивания), before — ограничение сверху (индексы >= before
        пропускаются). Возвращает (индекс первого слова совпадения,
        качество 0..1).

        Сначала ищется точная триграмма — это быстрый путь.  Если он ничего
        не дал (или дал слабый результат), используется запасной путь: берётся
        самое редкое длинное слово якоря и по его вхождениям перебираются
        возможные начала якоря.  Это спасает случаи, когда первые слова
        якоря искажены OCR.
        """
        n = len(anchor)
        if n < 3:
            return None
        span = int(n * span_mult) + 12
        best: tuple[int, float] | None = None
        for i in self.index.get(tuple(anchor[:3]), ()):
            if i <= after:
                continue
            if before is not None and i >= before:
                continue
            r = anchor_match_score(anchor, self.words[i:i + span])
            if r > (best[1] if best else 0):
                best = (i, r)
            if r >= 0.995:
                break
        if best is None or best[1] < 0.90:
            alt = self._locate_by_word(anchor, span, after, before=before)
            if alt and (best is None or alt[1] > best[1]):
                best = alt
        if best and best[1] >= min_ratio:
            return best
        return None

    def _locate_by_word(self, anchor: list[str], span: int,
                        after: int, before: int | None = None) -> tuple[int, float] | None:
        """Запасной поиск якоря по вхождениям самого редкого длинного слова."""
        cands = [(len(self.windex.get(w, ())), k, w)
                 for k, w in enumerate(anchor) if len(w) >= 6 and w in self.windex]
        if not cands:
            return None
        cands.sort()
        best: tuple[int, float] | None = None
        for _, k, w in cands[:3]:
            for p in self.windex[w]:
                st = p - k
                if st <= after:
                    continue
                if before is not None and st >= before:
                    continue
                r = anchor_match_score(anchor, self.words[st:st + span])
                if r > (best[1] if best else 0):
                    best = (st, r)
                if r >= 0.995:
                    return best
            if best and best[1] >= 0.85:
                break
        return best

    def line_of_word(self, i: int) -> int:
        if 0 <= i < len(self.word_line):
            return self.word_line[i]
        return -1

    def text_words(self, i0: int, i1: int) -> list[str]:
        return self.words[max(0, i0):max(0, i1)]

    def text_by_lines(self, a: int, b: int) -> str:
        out = []
        for ln, s in self.clean_lines:
            if a <= ln <= b:
                out.append(s)
        return "\n".join(out)

    def empty_runs(self, a: int, b: int, min_len: int = 2) -> int:
        """Сколько мест в диапазоне строк — пропуск OCR (пустые строки подряд).

        В нормальном наборе между абзацами бывает одна пустая строка;
        две и более подряд — обычно потерянный при распознавании кусок.
        """
        run = 0
        runs = 0
        for i in range(max(0, a - 1), min(len(self.raw_lines), b)):
            if not self.raw_lines[i].strip():
                run += 1
                if run == min_len:
                    runs += 1
            else:
                run = 0
        return runs


# ---------------------------------------------------------------------------
# границы текста произведения в 5-м издании
# ---------------------------------------------------------------------------

def find_body_start(vol: Volume, heading_line: int, search_limit: int = 400,
                    max_line: int | None = None) -> int:
    """Номер строки, где начинается основной текст (после заголовка главы)."""
    limit = (min(heading_line + search_limit, max_line)
             if max_line is not None else heading_line + search_limit)
    # 1) ищем заголовок главы
    chapter_line = None
    for ln, s in vol.clean_lines:
        if ln <= heading_line:
            continue
        if ln > limit:
            break
        if ((CHAPTER_RE.match(s) or CHAPTER_RE2.search(s))
                and len(s) < 90 and _letters_ratio_upper(s) >= 0.5):
            chapter_line = ln
            break
    start_from = chapter_line if chapter_line else heading_line
    body_limit = (min(start_from + 120, max_line)
                  if max_line is not None else start_from + 120)
    # 2) первая длинная прозаическая строка после заголовка главы
    for ln, s in vol.clean_lines:
        if ln <= start_from:
            continue
        if ln > body_limit:
            break
        if CAPTION_META_RE.match(s):
            continue
        if len(WORD_RE.findall(s)) >= 10 and _letters_ratio_upper(s) < 0.35:
            return ln
    return min(start_from + 1, max_line) if max_line is not None else start_from + 1


def find_body_end(vol: Volume, from_line: int, last_line: int) -> int:
    """Конец основного текста (перед разделом примечаний)."""
    for ln, s in vol.clean_lines:
        if ln <= from_line:
            continue
        if ln > last_line:
            break
        if NOTES_RE.match(s):
            return ln - 1
    return last_line


# ---------------------------------------------------------------------------
# якоря
# ---------------------------------------------------------------------------

def make_anchors(words: list[str], step: int = 200, size: int = 8,
                 offset: int = 0) -> list[tuple[int, list[str]]]:
    """Список (позиция, якорь) через равные промежутки по словам."""
    out = []
    i = offset
    limit = len(words) - size
    while i <= limit:
        chunk = words[i:i + size]
        if any(w.isdigit() for w in chunk):
            hi = min(i + max(1, step // 2), limit)
            chosen = None
            for j in range(i + 4, hi + 1, 4):
                cand = words[j:j + size]
                if not any(w.isdigit() for w in cand):
                    chosen = (j, cand)
                    break
            if chosen is not None:
                out.append(chosen)
        else:
            out.append((i, chunk))
        i += step
    return out


def compare_segments(a: list[str], b: list[str]) -> dict:
    """Сравнение двух фрагментов: сходство по буквам + конкретные различия.

    a — текст 5-го издания, b — текст раннего издания.
    """
    score, diffs = fuzzy_align(a, b)
    return {
        "words_a": len(a), "words_b": len(b),
        "delta": len(b) - len(a),          # насколько ранний текст короче/длиннее
        "similarity": round(score, 4),
        "diffs": [d for d in diffs if d["a"] or d["b"]][:60],
    }
