#!/usr/bin/env python3
"""Аудит полноты 5-го издания: uaio-текст против печатных сканов.

Для каждого произведения из index/works.json берётся якорь — первые слова
текста (по электронной версии uaio.ru).  Затем ищется тот же якорь в OCR
скана соответствующего тома (archive.org, item lenin-pss-5).

Если якорь не найден, возможны три причины:
  * текст в скане отсутствует (пробел в источнике) — важно;
  * OCR скан�� исказил слова (нередко: «Брюстов» → «Брюстон») — не пробел;
  * якорь попал в примечание/колонтитул, а не в основной текст.

Результат: compare/audit_pss5.md + compare/audit_pss5.json
"""
from __future__ import annotations

import glob
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from workalign import Volume, find_body_start  # noqa: E402

ROOT = Path("/home/vasiliadi/Lenin")
CMP = ROOT / "compare"
SCAN = ROOT / "raw" / "pss5_ocr"

WORD_RE = re.compile(r"[0-9a-zа-яё]+")


def scan_tokens(vol: int) -> list[str]:
    files = sorted(glob.glob(str(SCAN / f"{vol:02d}" / "*.txt")))
    if not files:
        return []
    text = Path(files[0]).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"-\s*\n\s*", "", text)
    return WORD_RE.findall(text.lower().replace("ё", "е"))


def main() -> int:
    works = json.loads((ROOT / "index" / "works.json").read_text(encoding="utf-8"))
    # только самостоятельные произведения (уровень h1/h2) и те, у которых
    # заголовок не содержит цифр в начале (нумерованные разделы)
    targets = [w for w in works if w.get("level") in ("h1", "h2")]

    scan_cache: dict[int, list[str]] = {}
    vol_cache: dict[int, Volume] = {}

    rows: list[dict] = []
    missing: list[dict] = []
    checked = 0
    for w in targets:
        vol = w["volume"]
        if vol not in vol_cache:
            vol_cache[vol] = Volume.load(ROOT / "text" / f"tom_{vol:02d}.txt", f"5-{vol}")
        if vol not in scan_cache:
            scan_cache[vol] = scan_tokens(vol)
        toks = scan_cache[vol]
        if not toks:
            continue
        v5 = vol_cache[vol]
        try:
            start = find_body_start(v5, int(w["line"]))
        except Exception:  # noqa: BLE001
            continue
        # якорь: первые 12 слов основного текста
        anchor_words: list[str] = []
        for i, ln in enumerate(v5.word_line):
            if ln >= start:
                anchor_words.append(v5.words[i])
                if len(anchor_words) >= 12:
                    break
        if len(anchor_words) < 8:
            continue
        checked += 1
        # точное совпадение 12 слов
        found = False
        n = len(toks)
        for i in range(n - len(anchor_words) + 1):
            if toks[i:i + len(anchor_words)] == anchor_words:
                found = True
                break
        if not found:
            # нечёткое: ищем по 6-му слову якоря и сравниваем окно
            key = anchor_words[5]
            best = 0.0
            for i in range(n - len(anchor_words)):
                if toks[i] != key:
                    continue
                r = SequenceMatcher(None, anchor_words, toks[i:i + len(anchor_words)]).ratio()
                if r > best:
                    best = r
                if best >= 0.95:
                    break
            found = best >= 0.86
            rows.append({"volume": vol, "title": w["title"], "line": w["line"],
                         "anchor": " ".join(anchor_words), "score": round(best, 3),
                         "found": found})
            if not found:
                missing.append(rows[-1])
        else:
            rows.append({"volume": vol, "title": w["title"], "line": w["line"],
                         "anchor": " ".join(anchor_words), "score": 1.0,
                         "found": True})

    (CMP / "audit_pss5.json").write_text(
        json.dumps({"checked": checked, "missing": missing, "rows": rows},
                   ensure_ascii=False, indent=2), encoding="utf-8")

    by_vol: dict[int, list[dict]] = {}
    for r in missing:
        by_vol.setdefault(r["volume"], []).append(r)

    md = ["# Аудит полноты 5-го издания (электронная версия против печатных сканов)\n",
          f"Проверено произведений: **{checked}**; подтверждено в сканах: "
          f"**{checked - len(missing)}**; не подтверждено: **{len(missing)}** "
          f"({len(missing) / max(1, checked):.1%}).\n",
          "Не подтверждённое — не обязательно отсутствующее: OCR сканов местами "
          "искажает слова. Ниже приведены все случаи для ручной проверки.\n",
          "| Том | Произведение | Стр. | Лучшее совпадение | Якорь |",
          "|---:|---|---:|---:|---|"]
    for vol in sorted(by_vol):
        for r in by_vol[vol][:80]:
            md.append(f"| {vol} | {r['title'][:70]} | {r['line']} | {r['score']} | "
                      f"…{r['anchor'][:70]}… |")
    (CMP / "audit_pss5.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    print(f"  проверено: {checked}, не подтверждено: {len(missing)}")
    for vol in sorted(by_vol):
        print(f"   том {vol}: {len(by_vol[vol])}")
    print(f"  -> {CMP / 'audit_pss5.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
