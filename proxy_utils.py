#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Проверка и нормализация HTTP-прокси (как в playerok-universal)."""

import re
from urllib.parse import quote
from typing import List, Optional, Tuple

import requests

_IP = r"(?:25[0-5]|2[0-4]\d|1\d{2}|[1-9]?\d)"
_IP_HOST = rf"{_IP}\.{_IP}\.{_IP}\.{_IP}"


def normalize_proxy_input(raw: str) -> str:
    """Приводит ввод к формату user:pass@host:port или host:port (без схемы)."""
    proxy = (raw or "").strip()
    if not proxy:
        return ""
    for prefix in ("https://", "http://", "socks5://", "socks4://"):
        if proxy.lower().startswith(prefix):
            proxy = proxy[len(prefix):]
            break
    if "@" in proxy:
        return proxy
    parts = proxy.split(":")
    if len(parts) >= 4 and parts[1].isdigit():
        host, port, user = parts[:3]
        passwd = ":".join(parts[3:])
        return f"{user}:{passwd}@{host}:{port}"
    return proxy


def _valid_host(host: str) -> bool:
    host = (host or "").strip()
    if not host or len(host) > 253:
        return False
    if re.fullmatch(_IP_HOST, host):
        return True
    return bool(re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9\-.]*[a-zA-Z0-9])?", host))


def _valid_port(port: str) -> bool:
    if not (port or "").isdigit():
        return False
    return 1 <= int(port) <= 65535


def _parse_proxy_parts(proxy: str) -> Optional[Tuple[str, str, Optional[str], Optional[str]]]:
    """host, port, user, password — password None если без авторизации."""
    proxy = normalize_proxy_input(proxy)
    if not proxy:
        return None
    if "@" in proxy:
        auth, rest = proxy.rsplit("@", 1)
        if auth.count(":") < 1 or rest.count(":") < 1:
            return None
        user, password = auth.split(":", 1)
        host, port = rest.rsplit(":", 1)
        if not user or not password:
            return None
        return host, port, user, password
    if proxy.count(":") != 1:
        return None
    host, port = proxy.split(":", 1)
    return host, port, None, None


def is_proxy_valid(proxy: str) -> bool:
    parts = _parse_proxy_parts(proxy)
    if not parts:
        return False
    host, port, user, password = parts
    if user is not None and not password:
        return False
    return _valid_host(host) and _valid_port(port)


def proxy_to_url(proxy: str) -> str:
    """URL для requests / Selenium."""
    bare = normalize_proxy_input(proxy)
    if not bare:
        return ""
    parts = _parse_proxy_parts(bare)
    if not parts:
        return f"http://{bare}"
    host, port, user, password = parts
    if user is None:
        return f"http://{host}:{port}"
    safe_user = quote(user, safe="")
    safe_password = quote(password or "", safe="")
    return f"http://{safe_user}:{safe_password}@{host}:{port}"


def mask_proxy(proxy: str) -> str:
    bare = normalize_proxy_input(proxy)
    if not bare:
        return "—"
    if "@" in bare:
        auth, host = bare.rsplit("@", 1)
        user = auth.split(":", 1)[0]
        return f"{user}:***@{host}"
    return bare


def dedupe_proxies(proxies: List[str]) -> List[str]:
    seen = set()
    result: List[str] = []
    for raw in proxies:
        norm = normalize_proxy_input(raw)
        if norm and norm not in seen:
            seen.add(norm)
            result.append(norm)
    return result


def check_proxy_working(
    proxy: str,
    timeout: int = 20,
) -> Tuple[bool, str]:
    bare = normalize_proxy_input(proxy)
    if not bare or not is_proxy_valid(bare):
        return False, "Неверный формат прокси"
    proxies = {"http": f"http://{bare}", "https": f"http://{bare}"}
    test_urls = (
        "https://playerok.com",
        "http://playerok.com",
        "https://api.ipify.org?format=json",
    )
    last_err = ""
    for url in test_urls:
        try:
            response = requests.get(
                url,
                proxies=proxies,
                timeout=timeout,
                allow_redirects=True,
            )
            if response.status_code < 500:
                return True, ""
            last_err = f"HTTP {response.status_code} ({url})"
        except Exception as exc:
            last_err = str(exc).strip() or "нет подключения"
    return False, last_err or "нет подключения"


def is_proxy_working(
    proxy: str,
    test_url: str = "https://playerok.com",
    timeout: int = 30,
) -> bool:
    bare = normalize_proxy_input(proxy)
    if not bare:
        return False
    if not is_proxy_valid(bare):
        return False
    proxies = {"http": f"http://{bare}", "https": f"http://{bare}"}
    try:
        response = requests.get(test_url, proxies=proxies, timeout=timeout, allow_redirects=True)
        return response.status_code < 404
    except Exception:
        return False


def find_working_proxy(proxies: List[str], timeout: int = 20) -> Tuple[Optional[str], str]:
    cleaned = dedupe_proxies(proxies)
    if not cleaned:
        return None, "Список прокси пуст"
    last_err = ""
    for proxy in cleaned:
        ok, err = check_proxy_working(proxy, timeout=timeout)
        if ok:
            return proxy, ""
        last_err = err
    return None, last_err or "Ни один прокси не ответил"


def format_proxy_hint() -> str:
    return "user:pass@host:port, host:port или host:port:user:pass"
