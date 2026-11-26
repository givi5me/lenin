#!/usr/bin/env python3
"""Извлечение из предисловий редакций сведений о составе изданий.

Ранние издания ПССЛ снабжены редакционными предисловиями, где прямо
сказано, какие произведения добавлены, какие исключены, какие напечатаны
«впервые» или восстановлены в полном виде.  Это первичный документ по
вопросу о редакторской правке.

Результат: compare/redakcii_izdaniy.md
"""
from __future__ import annotations

import glob
import re
import sys
from pathlib import Path

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
PRE = CMP / "predisloviya"

PATTERNS = [
    (r"не вошл|не вошедш", "не вошло в 1-е издание"),
    (r"исключен|исключено|исключены", "исключено"),
    (r"не ленинск|не принадлеж|не принадлежащ|ошибочно приписан|приписанные Ленину",
     "приписано не Ленину"),
    (r"впервые (публику|опубликов|напечат|печата|выход|изда|включ)",
     "впервые публикуется"),
    (r"новых произведени|новых материала|новых работы", "добавлено произведений"),
    (r"восстановлен|восстановленн|возвращен", "восстановлено"),
    (r"печатаются полностью|дается в полном виде|в полном виде|без пропуска",
     "напечатано полностью"),
    (r"пропуск|опущен", "пропущено"),
    (r"последние годы|годы смерти|незаконченн|дописа", "незаконченные тексты"),
    (r"подготовительн|не разыскан|не обнаружен|не найден", "подготовительные материалы"),
]

SPLIT = re.compile(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«(])")


def normalize(text: str) -> str:
    text = re.sub(r"-\s*\n\s*", "", text)
    text = re.sub(r"\n{2,}", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text


def sentences(text: str) -> list[str]:
    out = []
    for part in SPLIT.split(text):
        part = part.strip()
        if 25 <= len(part) <= 700:
            out.append(part)
    return out


def main() -> int:
    files = sorted(glob.glob(str(PRE / "izdanie_2" / "*.txt"))) + \
        sorted(glob.glob(str(PRE / "izdanie_4" / "*.txt")))
    if not files:
        print("нет предисловий")
        return 1

    md = ["# Редакционные предисловия: что менялось между изданиями\n",
          "Выдержки из предисловий редакций 2-го и 4-го изданий ПССЛ, в которых",
          "зафиксированы изменения состава: добавленные, исключённые, впервые",
          "опубликованные и восстановленные произведения.  Это прямое свидетельство",
          "редакторской работы над корпусом.\n"]
    stats: dict[str, int] = {}
    for f in files:
        edition = "2-е" if "izdanie_2" in f else "4-е"
        vol = Path(f).stem
        text = normalize(Path(f).read_text(encoding="utf-8", errors="replace"))
        hits: list[tuple[str, str]] = []
        for sent in sentences(text):
            low = sent.lower()
            for pat, label in PATTERNS:
                if re.search(pat, low):
                    hits.append((label, sent))
                    break
        if not hits:
            continue
        # убрать дубли
        seen: set[str] = set()
        uniq = []
        for label, sent in hits:
            key = sent[:120]
            if key in seen:
                continue
            seen.add(key)
            uniq.append((label, sent))
        md.append(f"\n## {edition} издание, {vol} ({len(uniq)} фрагментов)\n")
        for label, sent in uniq:
            stats[label] = stats.get(label, 0) + 1
            md.append(f"- **{label}** — {sent}")
    md.append("\n\n## Итог\n")
    md.append("| Тип изменения | Фрагментов |")
    md.append("|---|---:|")
    for _pattern, label in PATTERNS:
        md.append(f"| {label} | {stats.get(label, 0)} |")
    (CMP / "redakcii_izdaniy.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"  предисловий разобрано: {len(files)}")
    for label, cnt in sorted(stats.items(), key=lambda kv: -kv[1]):
        print(f"   {label}: {cnt}")
    print(f"  -> {CMP / 'redakcii_izdaniy.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
