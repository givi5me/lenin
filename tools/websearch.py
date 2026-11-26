#!/usr/bin/env python3
"""Мульти-провайдерный веб-поиск для задачи «скачать ПССЛ Ленина».

Провайдеры берутся из проекта /home/vasiliadi/4 (ключи в keys.env):
  tinyfish    — GET  https://api.search.tinyfish.ai       (4 ключа, Google-слой)
  keenable    — POST https://api.keenable.ai/v1/search    (свой индекс, + public-пул)
  ddgs        — метапоиск без ключа (bing/yandex/duckduckgo)
  firecrawl   — POST https://api.firecrawl.dev/v1/search   (2 кредита за 10 результатов)
  langsearch  — POST https://api.langsearch.com/v1/web-search (свой корпус)

Запуск:  /home/vasiliadi/4/.venv/bin/python -I tools/websearch.py "запрос" -p tinyfish,ddgs
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import Any

import requests

KEYS_ENV = "/home/vasiliadi/4/keys.env"


def load_keys(path: str = KEYS_ENV) -> dict[str, str]:
    keys: dict[str, str] = {}
    if not os.path.exists(path):
        return keys
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            keys[name.strip()] = value.strip().strip('"').strip("'")
    return keys


class Rotator:
    """Ротация списка ключей по кругу (TinyFish: 4 ключа)."""

    def __init__(self, raw: str):
        self.keys = [k.strip() for k in raw.split(",") if k.strip()]
        self.i = 0

    def next(self) -> str:
        key = self.keys[self.i % len(self.keys)]
        self.i += 1
        return key


def _norm(url: str, title: str, snippet: str, provider: str) -> dict[str, str]:
    return {
        "provider": provider,
        "url": (url or "").strip(),
        "title": " ".join((title or "").split()),
        "snippet": " ".join((snippet or "").split())[:400],
    }


# --------------------------------------------------------------------------- tinyfish
def search_tinyfish(query: str, count: int, keys: dict[str, str]) -> list[dict[str, str]]:
    raw = keys.get("TINYFISH_API_KEY", "")
    if not raw:
        return []
    rot = Rotator(raw)
    for _ in range(len(rot.keys)):
        resp = requests.get(
            "https://api.search.tinyfish.ai",
            params={"query": query, "max_results": min(count, 50)},
            headers={"X-API-Key": rot.next()},
            timeout=30,
        )
        if resp.status_code in (401, 403, 429):
            continue
        resp.raise_for_status()
        return [
            _norm(i.get("url", ""), i.get("title", ""), i.get("snippet", ""), "tinyfish")
            for i in resp.json().get("results", [])[:count]
            if i.get("url")
        ]
    return []


# --------------------------------------------------------------------------- keenable
def search_keenable(query: str, count: int, keys: dict[str, str]) -> list[dict[str, str]]:
    key = keys.get("KEENABLE_API_KEY", "")
    endpoints = [
        ("https://api.keenable.ai/v1/search", {"X-API-Key": key} if key else {}),
        ("https://api.keenable.ai/v1/search/public", {"X-Keenable-Title": "lenin-pssl"}),
    ]
    for url, extra in endpoints:
        headers = {"Content-Type": "application/json", **extra}
        payload = {"query": query, "max_results": min(count, 50), "snippet_max_length": 4000}
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
        except requests.RequestException:
            continue
        if resp.status_code in (402, 429):
            continue
        resp.raise_for_status()
        return [
            _norm(i.get("url", ""), i.get("title", ""), i.get("snippet") or i.get("description", ""), "keenable")
            for i in (resp.json().get("results") or [])[:count]
            if isinstance(i, dict) and i.get("url")
        ]
    return []


# --------------------------------------------------------------------------- ddgs
def search_ddgs(query: str, count: int, keys: dict[str, str]) -> list[dict[str, str]]:
    try:
        from ddgs import DDGS
    except ImportError:
        return []
    for backend in ("bing", "yandex", "duckduckgo"):
        try:
            with DDGS() as dd:
                raw = list(dd.text(query, max_results=min(count, 50), backend=backend))
        except Exception:
            raw = []
        if raw:
            return [
                _norm(i.get("href", ""), i.get("title", ""), i.get("body", ""), f"ddgs/{backend}")
                for i in raw[:count]
                if i.get("href")
            ]
    return []


# --------------------------------------------------------------------------- firecrawl
def search_firecrawl(query: str, count: int, keys: dict[str, str]) -> list[dict[str, str]]:
    key = keys.get("FIRECRAWL_API_KEY", "")
    if not key:
        return []
    resp = requests.post(
        "https://api.firecrawl.dev/v1/search",
        json={"query": query, "limit": min(count, 20)},
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=45,
    )
    if resp.status_code != 200:
        return []
    return [
        _norm(i.get("url", ""), i.get("title", ""), i.get("description", ""), "firecrawl")
        for i in (resp.json().get("data") or [])[:count]
        if i.get("url")
    ]


# --------------------------------------------------------------------------- langsearch
def search_langsearch(query: str, count: int, keys: dict[str, str]) -> list[dict[str, str]]:
    key = keys.get("LANGSEARCH_API_KEY", "")
    if not key:
        return []
    resp = requests.post(
        "https://api.langsearch.com/v1/web-search",
        json={"query": query, "count": min(count, 20)},
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        timeout=45,
    )
    if resp.status_code != 200:
        return []
    body = resp.json()
    if body.get("code") not in (None, 200, "200"):
        return []
    values = ((body.get("data") or {}).get("webPages") or {}).get("value") or []
    return [
        _norm(i.get("url", ""), i.get("name", ""), i.get("snippet", ""), "langsearch")
        for i in values[:count]
        if i.get("url")
    ]


PROVIDERS = {
    "tinyfish": search_tinyfish,
    "keenable": search_keenable,
    "ddgs": search_ddgs,
    "firecrawl": search_firecrawl,
    "langsearch": search_langsearch,
}


def dedupe(hits: list[dict[str, str]]) -> list[dict[str, str]]:
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for h in hits:
        norm = h["url"].rstrip("/").lower()
        if norm in seen:
            continue
        seen.add(norm)
        out.append(h)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("queries", nargs="+")
    ap.add_argument("-p", "--providers", default="tinyfish,keenable,ddgs")
    ap.add_argument("-n", "--count", type=int, default=10)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    keys = load_keys()
    names = [p.strip() for p in args.providers.split(",") if p.strip()]

    for query in args.queries:
        print(f"\n{'=' * 78}\nQUERY: {query}\n{'=' * 78}")
        collected: list[dict[str, str]] = []
        for name in names:
            fn = PROVIDERS.get(name)
            if fn is None:
                print(f"  [{name}] unknown provider")
                continue
            try:
                hits = fn(query, args.count, keys)
            except Exception as exc:  # noqa: BLE001
                print(f"  [{name}] ERROR: {type(exc).__name__}: {exc}")
                continue
            collected.extend(hits)
            print(f"  [{name}] {len(hits)} результатов")
            if args.json:
                for h in hits:
                    print(json.dumps(h, ensure_ascii=False))
            else:
                for h in hits:
                    print(f"    - {h['title'][:90]}\n      {h['url']}\n      {h['snippet'][:200]}")
            time.sleep(0.4)
        if not args.json:
            uniq = dedupe(collected)
            print(f"  [итого уникальных URL: {len(uniq)}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
