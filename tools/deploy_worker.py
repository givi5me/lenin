#!/usr/bin/env python3
"""Деплой Cloudflare Worker `lenin-embed` с зашифрованным секретом NVIDIA_API_KEY.

Читает CLOUDFLARE_ACCOUNT_ID, CLOUDFLARE_API_TOKEN и NVIDIA_API_KEY из окружения или .env.
Запуск:  python3 tools/deploy_worker.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER_JS = ROOT / "worker" / "worker.js"
SCRIPT_NAME = "lenin-embed"


def load_env() -> dict[str, str]:
    vals: dict[str, str] = {}
    for p in (Path.home() / ".env", ROOT / ".env"):
        if p.exists():
            for ln in p.read_text(encoding="utf-8").splitlines():
                if "=" in ln and not ln.lstrip().startswith("#"):
                    k, v = ln.split("=", 1)
                    vals[k.strip()] = v.strip()
    for k in ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "NVIDIA_API_KEY"):
        if os.environ.get(k):
            vals[k] = os.environ[k].strip()
    return vals


def cf_request(url: str, token: str, method: str = "GET", data: bytes | None = None, content_type: str = "application/json") -> dict:
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        msg = e.read().decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {e.code} {url}: {msg}") from e


def main() -> int:
    env = load_env()
    acct = env.get("CLOUDFLARE_ACCOUNT_ID", "")
    cf_tok = env.get("CLOUDFLARE_API_TOKEN", "")
    nv_key = env.get("NVIDIA_API_KEY", "")
    if not (acct and cf_tok and nv_key):
        sys.exit("Не заданы CLOUDFLARE_ACCOUNT_ID / CLOUDFLARE_API_TOKEN / NVIDIA_API_KEY")

    # 1. Получаем workers.dev поддомен аккаунта
    sub_resp = cf_request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/workers/subdomain",
        cf_tok,
    )
    subdomain = sub_resp["result"]["subdomain"]

    # 2. Загружаем ES-модуль воркера (multipart/form-data) с секретным биндингом NVIDIA_API_KEY
    boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
    metadata = {
        "main_module": "worker.js",
        "compatibility_date": "2025-01-01",
        "bindings": [
            {
                "type": "secret_text",
                "name": "NVIDIA_API_KEY",
                "text": nv_key,
            }
        ],
    }
    js_code = WORKER_JS.read_bytes()

    parts = [
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="metadata"; filename="metadata.json"\r\n'
        f"Content-Type: application/json\r\n\r\n"
        f"{json.dumps(metadata)}\r\n",
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="worker.js"; filename="worker.js"\r\n'
        f"Content-Type: application/javascript+module\r\n\r\n",
    ]
    body = parts[0].encode("utf-8") + parts[1].encode("utf-8") + js_code + f"\r\n--{boundary}--\r\n".encode("utf-8")

    up_resp = cf_request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/workers/scripts/{SCRIPT_NAME}",
        cf_tok,
        method="PUT",
        data=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    assert up_resp.get("success"), up_resp

    # 3. Включаем публичный маршрут <SCRIPT_NAME>.<subdomain>.workers.dev
    en_resp = cf_request(
        f"https://api.cloudflare.com/client/v4/accounts/{acct}/workers/scripts/{SCRIPT_NAME}/subdomain",
        cf_tok,
        method="POST",
        data=json.dumps({"enabled": True}).encode("utf-8"),
    )
    assert en_resp.get("success"), en_resp

    worker_url = f"https://{SCRIPT_NAME}.{subdomain}.workers.dev"
    print(f"Cloudflare Worker успешно развёрнут: {worker_url}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
