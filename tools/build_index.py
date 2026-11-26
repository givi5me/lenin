#!/usr/bin/env python3
"""Структурный указатель ПССЛ: том → работа → страница оригинала → строка в txt.

Источник разметки — HTML-тома uaio.ru: заголовки работ помечены <H1/H2/H3 ALIGN=CENTER>,
перед ними стоят якоря <A NAME=sNNN> (номера страниц оригинала).

Результат:
  index/works.json   — машиночитаемый указатель (с уровнем заголовка)
  index/works.tsv    — тот же в TSV (том, страница, строка, заголовок)
  index/oglavlenie.md — читаемое оглавление по томам
  index/anchors.tsv  — все якоря (страницы оригинала) с позициями в txt
  index/headings_all.json — ВСЕ заголовки HTML (включая служебные) с уровнем
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fetch_pssl import ROOT, TEXT, UAIO_RAW, html_to_text  # noqa: E402

INDEX = ROOT / "index"

# Служебные заголовки, которые не являются самостоятельными произведениями
SERVICE = re.compile(
    r"^(СОДЕРЖАНИЕ|ОГЛАВЛЕНИЕ|ПРЕДИСЛОВИЕ|ВВЕДЕНИЕ|УКАЗАТЕЛЬ|ПРИМЕЧАНИЯ|"
    r"ПРИМЕЧАНИЯ И ССЫЛКИ|ЛИТЕРАТУРА|СПИСОК|ПОСЛЕСЛОВИЕ|ПРИЛОЖЕНИЕ|"
    r"БИБЛИОГРАФИЯ|ПРОИЗВЕДЕНИЯ, НАПИСАННЫЕ ДО ОКТЯБРЬСКОЙ РЕВОЛЮЦИИ|"
    r"ЛЕНИНСКИЙ АРХИВ|ПРИМЕЧАНИЕ К ПРЕДИСЛОВИЮ)$",
    re.IGNORECASE,
)

# Титульные/выходные данные — их нельзя считать произведениями
FRONT_MATTER = re.compile(
    r"^(ПОЛНОЕ СОБРАНИЕ СОЧИНЕНИЙ|В\. ?И\. ?ЛЕНИН|В\. ?И\. ?УЛЬЯНОВ|"
    r"ЛЕНИН|ИЗДАНИЕ ПЯТОЕ|ИЗДАНИЕ ВТОРОЕ|ИЗДАНИЕ ПЕРВОЕ|"
    r"ИНСТИТУТ МАРКСИЗМА-ЛЕНИНИЗМА.*|ИЗДАТЕЛЬСТВО ПОЛИТИЧЕСКОЙ ЛИТЕРАТУРЫ|"
    r"ИЗДАТЕЛЬСТВО.*|МОСКВА.*|ТОМ|ПРОЛЕТАРИИ ВСЕХ СТРАН.*|"
    r"ПЕЧАТАЕТСЯ ПО ПОСТАНОВЛЕНИЮ.*)$",
    re.IGNORECASE,
)

# Номер страницы, прилипший к заголовку в оглавлении: «ЗАГОЛОВОК 26»
TRAILING_PAGE = re.compile(r"\s+_?\d{1,4}\s*$")


def clean_title(title: str) -> str:
    return TRAILING_PAGE.sub("", title).strip()


def line_of(txt: str, offset: int) -> int:
    """Номер строки (1-based) в тексте по смещению символа."""
    return txt.count("\n", 0, max(0, offset)) + 1


def main() -> int:
    INDEX.mkdir(parents=True, exist_ok=True)
    works: list[dict] = []
    all_headings: list[dict] = []
    anchors_out: list[str] = ["\t".join(["volume", "anchor", "line"])]
    toc_md: list[str] = ["# Оглавление Полного собрания сочинений В. И. Ленина (изд. 5)",
                          "",
                          "Источник: uaio.ru/vil — гипертекстовая версия 5-го издания ПССЛ.",
                          "«Стр.» — номер страницы оригинальной печатной редакции;",
                          "«стр.» — номер строки в соответствующем `text/tom_NN.txt`.",
                          ""]

    for vol in range(1, 56):
        html_path = UAIO_RAW / f"{vol:02d}.htm"
        txt_path = TEXT / f"tom_{vol:02d}.txt"
        if not html_path.exists() or not txt_path.exists():
            print(f"  пропуск тома {vol}: нет исходника")
            continue
        events: list = []
        txt = html_to_text(html_path.read_bytes(), events=events)

        # якоря страниц оригинала (в событиях уже готовые номера строк)
        anchor_lines: dict[str, int] = {}
        for ev in events:
            if ev[0] == "anchor":
                anchor_lines[ev[1]] = ev[2]
        for name, ln in sorted(anchor_lines.items(), key=lambda kv: kv[1]):
            anchors_out.append(f"{vol}\t{name}\t{ln}")

        # заголовки работ: сопоставляем с ближайшим якорем страницы
        current_page = ""
        vol_works: list[dict] = []
        seen_titles: dict[str, dict] = {}
        for ev in events:
            if ev[0] == "anchor":
                current_page = ev[1]
            elif ev[0] == "heading":
                _, level, raw_title, line = ev
                title = re.sub(r"\s+", " ", raw_title).strip()
                title = title.replace("&laquo;", "«").replace("&raquo;", "»")
                title = title.replace("&mdash;", "—").replace("&ndash;", "–")
                title = title.replace(chr(34), '"')
                all_headings.append({"volume": vol, "level": level,
                                     "title": title, "line": line,
                                     "page": current_page})
                if not title or SERVICE.match(title) or FRONT_MATTER.match(title):
                    continue
                if len(title) < 8:
                    continue
                m = re.match(r"^s?(\d+)$", current_page)
                page_num = int(m.group(1)) if m else ""
                # в оглавлении заголовок дублируется (с номером страницы) —
                # из двух записей оставляем последний (это сам заголовок работы)
                key = clean_title(title).lower()
                entry = {
                    "volume": vol,
                    "level": level,
                    "title": clean_title(title),
                    "anchor": current_page,
                    "page": page_num,
                    "line": line,
                }
                if key in seen_titles:
                    vol_works.remove(seen_titles[key])
                seen_titles[key] = entry
                vol_works.append(entry)
        vol_works.sort(key=lambda w: w["line"])
        works.extend(vol_works)
        toc_md.append(f"## Том {vol}")
        toc_md.append("")
        if vol_works:
            toc_md.append("| Стр. оригинала | Стр. в txt | Произведение |")
            toc_md.append("|---:|---:|---|")
            for w in vol_works:
                title = w["title"].replace("|", "\\|")
                toc_md.append(f"| {w['page']} | {w['line']} | {title} |")
        else:
            toc_md.append("_заголовки не распознаны_")
        toc_md.append("")
        print(f"  том {vol:02d}: {len(vol_works)} работ", flush=True)

    (INDEX / "works.json").write_text(
        json.dumps(works, ensure_ascii=False, indent=2), encoding="utf-8")
    (INDEX / "headings_all.json").write_text(
        json.dumps(all_headings, ensure_ascii=False, indent=2), encoding="utf-8")
    (INDEX / "works.tsv").write_text(
        "\n".join(["\t".join(["volume", "page", "line", "title"])] +
                  ["\t".join([str(w["volume"]), str(w["page"]), str(w["line"]),
                              w["title"].replace("\t", " ")]) for w in works]) + "\n",
        encoding="utf-8")
    (INDEX / "anchors.tsv").write_text("\n".join(anchors_out) + "\n", encoding="utf-8")
    (INDEX / "oglavlenie.md").write_text("\n".join(toc_md), encoding="utf-8")
    print(f"\n  всего работ: {len(works)}")
    print(f"  указатели -> {INDEX}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
