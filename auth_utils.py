#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Валидация и разбор PlayerOK auth (JWT / Cookie Header String)."""

import base64
import json
import re
from typing import Any, Dict, List, Optional


def parse_cookie_string(cookie_str: str) -> Dict[str, str]:
    """Парсит Header String из Cookie-Editor. Достаточно token=..."""
    result: Dict[str, str] = {}
    if not cookie_str:
        return result
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key and value:
            result[key] = value
    return result


def is_cookies_valid(cookie_str: str) -> bool:
    if not cookie_str or "=" not in cookie_str:
        return False
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            return False
        key, value = part.split("=", 1)
        if not key.strip() or not value.strip():
            return False
    return True


def is_token_valid(token: str) -> bool:
    if not re.match(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$", token or ""):
        return False
    try:
        header, payload, signature = token.split(".")
        for part in (header, payload, signature):
            padding = "=" * (-len(part) % 4)
            base64.urlsafe_b64decode(part + padding)
        return True
    except Exception:
        return False


def resolve_playerok_credentials(config: dict) -> Optional[Any]:
    """JWT (основной) → playerok_cookies (опционально, если JWT не задан)."""
    jwt = (config.get("playerok_jwt_token") or "").strip()
    if jwt:
        return jwt
    cookies = config.get("playerok_cookies")
    if cookies:
        if isinstance(cookies, str) and cookies.strip():
            return cookies.strip()
        if isinstance(cookies, dict) and cookies:
            return cookies
    return None


def is_user_agent_valid(ua: str) -> bool:
    if not ua or not (10 <= len(ua) <= 512):
        return False
    allowed = (
        "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
        "0123456789!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~ "
    )
    return all(c in allowed for c in ua)


def get_playerok_credentials_candidates(config: dict) -> List[Any]:
    """Return auth options in the order they should be tried (cookies first)."""
    candidates: List[Any] = []
    seen: set = set()

    def _add(item: Any) -> None:
        key = item if isinstance(item, str) else json.dumps(item, sort_keys=True)
        if key not in seen:
            seen.add(key)
            candidates.append(item)

    cookies = config.get("playerok_cookies")
    if isinstance(cookies, str) and cookies.strip():
        cookie_value = cookies.strip()
        if is_cookies_valid(cookie_value):
            _add(cookie_value)
    elif isinstance(cookies, dict) and cookies:
        _add(cookies)

    jwt = (config.get("playerok_jwt_token") or "").strip()
    if jwt:
        _add(jwt)

    return candidates


def has_playerok_auth(config: dict) -> bool:
    creds = resolve_playerok_credentials(config)
    if creds is None:
        return False
    if isinstance(creds, str):
        if creds.startswith("eyJ"):
            return is_token_valid(creds)
        return is_cookies_valid(creds)
    return bool(creds)
