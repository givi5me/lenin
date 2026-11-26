#!/usr/bin/env python3
"""Общие функции для сопоставления изданий сочинений Ленина.

* детекция заголовков произведений в текстах томов (1-е, 2-е, 4-е издания);
* нормализация названий для сопоставления рубрик разных изданий;
* выравнивание и подсчёт различий между текстами одного произведения
  в разных изданиях.
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

# ---------------------------------------------------------------------------
# детекция заголовков
# ---------------------------------------------------------------------------

# служебные строки: колонтитулы, титулы, рубрики издания
FURNITURE = re.compile(
    r"^(СОБРАНИЕ\s+СОЧИНЕНИЙ|СОЧИНЕНИЯ|СОЧИНЕНИЙ|ТОМ|Т\.\s*\d|ПРОЛЕТАРИИ|"
    r"ПРЕДИСЛОВИЕ|ПРЕДИСЛОВIЕ|ПРИМЕЧАНИЯ|ПРИМЕЧАНIЯ|СОДЕРЖАНИЕ|ОГЛАВЛЕНИЕ|"
    r"УКАЗАТЕЛЬ|ОГЛАВЛЕНИ[ЕЯ]|ГОСУДАРСТВЕННОЕ\s+ИЗДАТЕЛЬСТВО|ИЗДАТЕЛЬСТВО|"
    r"ПОЛИТИЧЕСКОЙ\s+ЛИТЕРАТУРЫ|ПРОЛЕТАРИИ\s+ВСЕХ\s+СТРАН|ЦЕНТРАЛЬНЫЙ\s+КОМИТЕТ|"
    r"ИНСТИТУТ\s+МАРКСА|РАБОЧЕЕ\s+ИЗДАТЕЛЬСТВО|ЦЕНТРАЛЬНЫЙ\s+КОМИТЕТ\s+ВКП|"
    r"ПАРТИЙНОЕ\s+ИЗДАТЕЛЬСТВО|ПОЛНОЕ\s+СОБРАНИЕ\s+СОЧИНЕНИЙ|"
    r"ИЗДАНИЕ\s+(ПЕРВОЕ|ВТОРОЕ|ТРЕТЬЕ|ЧЕТВЕРТОЕ|ПЯТОЕ)|МОСКВА|ЛЕНИНГРАД|"
    r"В\.?\s*И\.?\s*ЛЕНИН|Н\.\s*ЛЕНИН|УЛЬЯНОВ|ГОСУДАРСТВЕННОЕ\s+ИЗДАТЕЛЬСТВО)",
    re.IGNORECASE,
)

# строка почти целиком из заглавных букв — кандидат в заголовок
UPPER_RE = re.compile(r"[A-ZА-ЯЁ][A-ZА-ЯЁ\s«»„“”\"'’‘.,;:()\-–—!?0-9/]{6,}")


def _mostly_upper(s: str, ratio: float = 0.8) -> bool:
    letters = [c for c in s if c.isalpha()]
    if len(letters) < 10:
        return False
    up = sum(1 for c in letters if c.isupper())
    return up / len(letters) >= ratio


def _clean_heading(s: str) -> str:
    s = s.replace("­", "").replace("¬", " ")
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .,:;—–-•·*\"'`«»")


def find_headings(text: str, min_len: int = 12, header_repeat: int = 3) -> list[dict]:
    """Ищет заголовки произведений в тексте тома.

    Возвращает список {'title', 'line', 'end_line'} — заголовок может
    состоять из нескольких строк (до трёх подряд). Повторяющиеся заголовки
    (колонтитулы) оставляются только в первом вхождении.
    """
    lines = text.split("\n")
    cands: list[tuple[int, str]] = []
    for i, raw in enumerate(lines):
        s = raw.strip()
        if len(s) < min_len or not _mostly_upper(s):
            continue
        # не начинается и не заканчивается цифрой (номера страниц/пунктов)
        if s[0].isdigit() or s[-1].isdigit():
            continue
        # мусор OCR: слишком много не-буквенных знаков
        core = re.sub(r"\s", "", s)
        letters = sum(1 for c in core if c.isalpha())
        if letters / max(1, len(core)) < 0.72:
            continue
        # сноски вида «ПИСЬМА ИЗ ДАЛЕКА 1)»
        s = re.sub(r"\s*\d+\)\s*$", "", s).strip()
        cands.append((i, s))

    out: list[dict] = []
    k = 0
    while k < len(cands):
        i, s = cands[k]
        parts = [s]
        j = k + 1
        # присоединяем следующие кандидаты, если они рядом (в пределах 2 строк)
        while j < len(cands) and cands[j][0] - cands[k + len(parts) - 1][0] <= 2:
            parts.append(cands[j][1])
            j += 1
        title = _clean_heading(" ".join(parts))
        if title and not FURNITURE.match(title):
            out.append({"title": title, "line": i + 1,
                        "end_line": cands[j - 1][0] + 1})
        k = j

    # колонтитулы: один и тот же заголовок повторяется на many страницах
    counts: dict[str, int] = {}
    for h in out:
        counts[norm_title(h["title"])] = counts.get(norm_title(h["title"]), 0) + 1
    seen: set[str] = set()
    res = []
    for h in out:
        key = norm_title(h["title"])
        if counts.get(key, 0) >= header_repeat:
            if key in seen:
                continue
            seen.add(key)
        res.append(h)
    return res


# ---------------------------------------------------------------------------
# нормализация названий
# ---------------------------------------------------------------------------

DROP_WORDS = re.compile(
    r"\b(см\.?\s*также|см\.|также|продолжение|окончание|начало|"
    r"перевод|в\s+переводе|письмо|письма|доклад|докладная|записка|заметка|"
    r"статья|речь|выступление|интервью|открытое\s+письмо)\b",
    re.IGNORECASE,
)

ROMAN = re.compile(r"^[IVXLC]{1,6}\b")


def norm_title(s: str) -> str:
    """Нормализация названия для сопоставления между изданиями."""
    s = s.replace("ё", "е").replace("Ё", "Е")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("„", '"').replace("“", '"').replace("”", '"')
    s = s.replace("«", '"').replace("»", '"')
    s = re.sub(r"[^\w\s\"]", " ", s, flags=re.UNICODE)
    s = s.lower()
    s = re.sub(r"\b[ivxlc]{1,6}\b", " ", s)          # римские номера разделов
    s = re.sub(r"\b\d{1,4}\b", " ", s)               # номера
    s = re.sub(r"\s+", " ", s).strip()
    s = DROP_WORDS.sub(" ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def title_key(s: str) -> str:
    """Ключ сопоставления: нормализованное название + ключевые слова."""
    n = norm_title(s)
    words = [w for w in n.split() if len(w) > 2]
    return " ".join(words)


def sim(a: str, b: str) -> float:
    """Схожесть двух названий (0..1)."""
    ka, kb = title_key(a), title_key(b)
    if not ka or not kb:
        return 0.0
    if ka == kb:
        return 1.0
    return SequenceMatcher(None, ka, kb).ratio()


# ---------------------------------------------------------------------------
# текстовое сопоставление
# ---------------------------------------------------------------------------

WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")


def words(text: str) -> list[str]:
    return WORD_RE.findall(text.lower().replace("ё", "е"))


def text_similarity(a: str, b: str) -> float:
    """Доля общих слов (мультимножественное пересечение) двух текстов."""
    from collections import Counter
    ca, cb = Counter(words(a)), Counter(words(b))
    if not ca or not cb:
        return 0.0
    common = sum((ca & cb).values())
    return common / max(sum(ca.values()), sum(cb.values()))


def diff_blocks(a: str, b: str, context: int = 0) -> list[tuple[str, str]]:
    """Возвращает список расхождений (фрагмент из a, фрагмент из b)."""
    aw, bw = words(a), words(b)
    sm = SequenceMatcher(None, aw, bw, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        out.append((" ".join(aw[i1:i2]), " ".join(bw[j1:j2])))
    return out
