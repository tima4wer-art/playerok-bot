#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PlayerOK HTTP-клиент через GraphQL API.
Авторизация: JWT/token из Header String.
"""

import json
import os
import re
import html
import shutil
import tempfile
import time
from datetime import datetime
from threading import RLock
from typing import Dict, List, Any, Optional, Tuple

import requests

from auth_utils import parse_cookie_string
from proxy_utils import proxy_to_url

try:
    from curl_cffi.requests import Session as CurlSession
except ImportError:
    CurlSession = None

try:
    import tls_requests
except ImportError:
    tls_requests = None

GRAPHQL_URL = "https://playerok.com/graphql"
REQUEST_TIMEOUT = 30
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/143.0.0.0 Safari/537.36"
)

BOT_CHECK_SIGS = (
    "<title>Just a moment...</title>",
    "window._cf_chl_opt",
    "Enable JavaScript and cookies to continue",
    "Checking your browser before accessing",
    "cf-browser-verification",
    "Cloudflare Ray ID",
)

_CACERT_SRC = os.path.join(os.path.dirname(__file__), "playerok_cacert.pem")

def _parse_chat_timestamp(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    raw = str(value).strip().replace("Z", "+00:00")
    if "T" not in raw and " " in raw:
        raw = raw.replace(" ", "T", 1)
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None

PERSISTED = {
    "deals": "591b0e6d036c2120c8f95b97dbfdf5635df3747cd901f4895e009935229417ef",
    "deal": "e572582c52871c15c3278d46c649c7ec70dd4711d80661a4aa3cc67b48823e3e",
    "chatMessages": "8e795b5d1562a14662a60b82d44255586ba1946d743214823dcf064df76d704e",
    "chats": "4ff10c34989d48692b279c5eccf460c7faa0904420f13e380597b29f662a8aa4",
    "itemPriorityStatuses": "b922220c6f979537e1b99de6af8f5c13727daeff66727f679f07f986ce1c025a",
    "items": "d79d6e2921fea03c5f1515a8925fbb816eacaa7bcafe03eb47a40425ef49601e",
}

PRIORITY_STATUS_ID = "1f00f21b-7768-62a0-296f-75a31ee8ce72"
RELIST_MODES = ("free", "promotion", "auto")

QUERY_PUBLISH_ITEM = (
    "mutation publishItem($input: PublishItemInput!) {\n"
    "  publishItem(input: $input) { id slug status name __typename }\n}"
)

QUERY_INCREASE_PRIORITY = (
    "mutation increaseItemPriorityStatus($input: PublishItemInput!) {\n"
    "  increaseItemPriorityStatus(input: $input) { id slug status name sequence __typename }\n}"
)

QUERY_VIEWER = (
    "query viewer {\n  viewer {\n    id\n    username\n    email\n    role\n    __typename\n  }\n}"
)

QUERY_UPDATE_DEAL = (
    "mutation updateDeal($input: UpdateItemDealInput!) {\n"
    "  updateDeal(input: $input) {\n    id\n    status\n    __typename\n  }\n}"
)

QUERY_ITEM = (
    "query item($id: UUID!) {\n"
    "  item(id: $id) {\n"
    "    id\n    name\n    status\n    mayBePublished\n    price\n    rawPrice\n    feeMultiplier\n    slug\n    __typename\n  }\n}"
)

RELISTABLE_STATUSES = frozenset({"SOLD", "EXPIRED", "DRAFT", "DECLINED", "BLOCKED"})
DEAL_FINISHED_STATUSES = frozenset({
    "CONFIRMED", "CONFIRMED_AUTOMATICALLY", "ROLLED_BACK",
})

QUERY_SEND_MESSAGE = (
    "mutation createChatMessage($input: CreateChatMessageInput!, $file: Upload) {\n"
    "  createChatMessage(input: $input, file: $file) {\n"
    "    id\n    text\n    createdAt\n    __typename\n  }\n}"
)

QUERY_CHATS = (
    "query chats($pagination: Pagination!, $filter: ChatFilter!) {\n"
    "  chats(pagination: $pagination, filter: $filter) {\n"
    "    edges {\n"
    "      node {\n"
    "        id\n"
    "        unreadMessagesCounter\n"
    "        participants { id username __typename }\n"
    "        lastMessage {\n"
    "          id\n"
    "          text\n"
    "          createdAt\n"
    "          user { id username __typename }\n"
    "          __typename\n"
    "        }\n"
    "        __typename\n"
    "      }\n"
    "      __typename\n"
    "    }\n"
    "    pageInfo { hasNextPage endCursor __typename }\n"
    "    __typename\n"
    "  }\n"
    "}"
)

QUERY_CHAT_MESSAGES = (
    "query chatMessages($pagination: Pagination!, $filter: ChatMessageFilter!) {\n"
    "  chatMessages(pagination: $pagination, filter: $filter) {\n"
    "    edges {\n"
    "      node {\n"
    "        id\n"
    "        text\n"
    "        createdAt\n"
    "        user { id username __typename }\n"
    "        __typename\n"
    "      }\n"
    "      __typename\n"
    "    }\n"
    "    pageInfo { hasNextPage endCursor __typename }\n"
    "    __typename\n"
    "  }\n"
    "}"
)

QUERY_DEALS = (
    "query deals($pagination: PaginationInput!, $filter: ItemDealsFilterInput!, "
    "$showForbiddenImage: Boolean!) {\n"
    "  deals(pagination: $pagination, filter: $filter, showForbiddenImage: $showForbiddenImage) {\n"
    "    edges {\n"
    "      node {\n"
    "        id\n"
    "        status\n"
    "        chat { id __typename }\n"
    "        user { id username __typename }\n"
    "        item { id name price __typename }\n"
    "        __typename\n"
    "      }\n"
    "      __typename\n"
    "    }\n"
    "    pageInfo { hasNextPage endCursor __typename }\n"
    "    __typename\n"
    "  }\n"
    "}"
)

QUERY_DEAL = (
    "query deal($id: UUID!, $hasSupportAccess: Boolean!, $showForbiddenImage: Boolean!) {\n"
    "  deal(id: $id, hasSupportAccess: $hasSupportAccess, showForbiddenImage: $showForbiddenImage) {\n"
    "    id\n"
    "    status\n"
    "    commentFromBuyer\n"
    "    chat { id __typename }\n"
    "    obtainingFields {\n"
    "      label\n"
    "      value\n"
    "      copyable\n"
    "      __typename\n"
    "    }\n"
    "    item {\n"
    "      id\n"
    "      name\n"
    "      price\n"
    "      rawPrice\n"
    "      feeMultiplier\n"
    "      status\n"
    "      slug\n"
    "      comment\n"
    "      description\n"
    "      mayBePublished\n"
    "      dataFields {\n"
    "        label\n"
    "        value\n"
    "        copyable\n"
    "        __typename\n"
    "      }\n"
    "      __typename\n"
    "    }\n"
    "    testimonial {\n"
    "      id\n"
    "      rating\n"
    "      text\n"
    "      createdAt\n"
    "      __typename\n"
    "    }\n"
    "    __typename\n"
    "  }\n"
    "}"
)

FULL_QUERIES = {
    "chats": QUERY_CHATS,
    "chatMessages": QUERY_CHAT_MESSAGES,
    "deals": QUERY_DEALS,
    "deal": QUERY_DEAL,
}

LINK_PATTERN = re.compile(
    r'https?://[^\s<>"{}|\\^`\[\]]+|'
    r'(?:www\.)?(?:instagram\.com|t\.me|telegram\.me|youtube\.com|youtu\.be|'
    r'tiktok\.com|vk\.com|vk\.ru|twitter\.com|x\.com|discord\.gg|'
    r'twitch\.tv|ok\.ru|facebook\.com|fb\.com|threads\.net)/[^\s<>"{}|\\^`\[\]]+|'
    r'@[a-zA-Z0-9_]{4,32}\b|'
    r'\bt\.me/[+\w\-]+',
    re.IGNORECASE,
)


def extract_link_from_text(text: str) -> Optional[str]:
    """Извлечь ссылку из текста: URL, t.me, @username и т.д."""
    if not text or not str(text).strip():
        return None
    text = str(text).strip()

    m = re.search(r'https?://[^\s<>"{}|\\^`\[\]]+', text, re.I)
    if m:
        return m.group(0).rstrip(".,);]")

    m = LINK_PATTERN.search(text)
    if m:
        link = m.group(0).strip()
        if link.startswith("@"):
            return f"https://t.me/{link[1:]}"
        if not link.startswith("http"):
            link = "https://" + link.lstrip("(/")
        return link.rstrip(".,);]")

    return None

ORDER_ID_CMD_PATTERN = re.compile(
    r'^(id|айди|номер|номер\s*заказа|order\s*id|id\s*заказа|№\s*заказа)\s*[!.]?$',
    re.IGNORECASE,
)

REFILL_PATTERN = re.compile(
    r'refil[l]?\s*#?\s*([a-f0-9\-]{8,})',
    re.IGNORECASE,
)


class PlayerokParser:
    """HTTP-клиент PlayerOK через GraphQL."""

    def __init__(
        self,
        login: str = None,
        password: str = None,
        cookies_dict=None,
        headless: bool = True,
        proxy: str = "",
        user_agent: str = "",
    ):
        self.login = login
        self.password = password
        self.cookies_dict = cookies_dict
        self._cookies: Dict[str, str] = {}
        self.jwt_token: Optional[str] = None
        self.user_id: Optional[str] = None
        self.username: Optional[str] = None
        self.mode = "http"
        self.user_agent = (user_agent or "").strip() or DEFAULT_USER_AGENT
        self.proxy = proxy_to_url((proxy or "").strip())
        self.last_error = ""
        self.quiet = True
        self._request_lock = RLock()
        self._curl_session = None
        self._tls_client = None
        self._transport = "curl_cffi" if CurlSession is not None else "requests"

        self._init_cookies(cookies_dict)
        self._setup_cert()
        self._refresh_clients()
        if self.proxy:
            conn_note = f", proxy={self.proxy}"
        else:
            conn_note = ", direct (VPN/без прокси)"
        self._log(
            f"✅ Парсер инициализирован (HTTP/GraphQL, {self._transport}{conn_note})",
            force=True,
        )

    def _log(self, msg: str, *, force: bool = False):
        if force or not self.quiet:
            try:
                print(msg)
            except UnicodeEncodeError:
                print(str(msg).encode("ascii", "replace").decode("ascii"))

    def _init_cookies(self, cookies_dict):
        self._cookies = {}
        self.jwt_token = None
        if isinstance(cookies_dict, str):
            raw = cookies_dict.strip()
            if raw.startswith("eyJ"):
                self._cookies = {"token": raw}
                self.jwt_token = raw
            elif "=" in raw:
                self._cookies = parse_cookie_string(raw)
                token = self._cookies.get("token", "")
                if token.startswith("eyJ"):
                    self.jwt_token = token
        elif isinstance(cookies_dict, dict):
            self._cookies = {k: str(v) for k, v in cookies_dict.items() if k and v}
            token = self._cookies.get("token", "")
            if token.startswith("eyJ"):
                self.jwt_token = token

    def _setup_cert(self):
        self._tmp_cert_path = os.path.join(tempfile.gettempdir(), "playerok_cacert.pem")
        if os.path.isfile(_CACERT_SRC):
            shutil.copyfile(_CACERT_SRC, self._tmp_cert_path)
        else:
            self._tmp_cert_path = True

    def _refresh_clients(self):
        if self._curl_session:
            try:
                self._curl_session.close()
            except Exception:
                pass
        if self._tls_client:
            try:
                self._tls_client.close()
            except Exception:
                pass

        proxy = self.proxy or None
        if CurlSession is not None:
            self._curl_session = CurlSession(
                impersonate="chrome",
                timeout=REQUEST_TIMEOUT,
                proxy=proxy,
                verify=self._tmp_cert_path,
            )
        else:
            self._curl_session = requests.Session()
            self._curl_session.trust_env = False
            if proxy:
                self._curl_session.proxies = {"http": proxy, "https": proxy}

        if tls_requests is not None:
            self._tls_client = tls_requests.Client(proxy=proxy)
        else:
            self._tls_client = None

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self._cookies.items())

    def _base_headers(self, operation: str) -> Dict[str, str]:
        return {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
            "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "access-control-allow-headers": "sentry-trace, baggage",
            "apollo-require-preflight": "true",
            "apollographql-client-name": "web",
            "content-type": "application/json",
            "cookie": self._cookie_header(),
            "priority": "u=1, i",
            "origin": "https://playerok.com",
            "referer": "https://playerok.com/",
            "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
            "sec-ch-ua-arch": '"x86"',
            "sec-ch-ua-bitness": '"64"',
            "sec-ch-ua-full-version": '"146.0.7680.180"',
            "sec-ch-ua-full-version-list": '"Chromium";v="146.0.7680.180", "Not-A.Brand";v="24.0.0.0", "Google Chrome";v="146.0.7680.180"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-model": '""',
            "sec-ch-ua-platform": '"Windows"',
            "sec-ch-ua-platform-version": '"19.0.0"',
            "sec-fetch-dest": "empty",
            "sec-fetch-mode": "cors",
            "sec-fetch-site": "same-origin",
            "user-agent": self.user_agent,
            "x-apollo-operation-name": operation,
            "x-gql-op": operation,
            "x-gql-path": "/",
            "x-timezone-offset": "-240",
        }

    def _is_bot_check(self, text: str) -> bool:
        return any(sig in (text or "") for sig in BOT_CHECK_SIGS)

    def _merge_cookies_from_response(self, r) -> None:
        """Подтягивает Set-Cookie с ответа, не затирая JWT."""
        if not r:
            return
        saved_token = self._cookies.get("token")
        try:
            jar = getattr(r, "cookies", None)
            if jar is not None:
                if hasattr(jar, "items"):
                    for name, value in jar.items():
                        if name and value is not None:
                            self._cookies[str(name)] = str(value)
                elif hasattr(jar, "keys"):
                    for name in jar.keys():
                        val = jar.get(name) if hasattr(jar, "get") else jar[name]
                        if val is not None:
                            self._cookies[str(name)] = str(val)
        except Exception:
            pass
        try:
            raw_headers = getattr(r, "headers", None)
            if raw_headers:
                for key, val in raw_headers.items():
                    if key.lower() != "set-cookie":
                        continue
                    chunk = val.split("=", 1)
                    if len(chunk) == 2:
                        name = chunk[0].strip()
                        value = chunk[1].split(";", 1)[0].strip()
                        if name and value:
                            self._cookies[name] = value
        except Exception:
            pass
        try:
            sess = self._curl_session
            if sess and hasattr(sess, "cookies"):
                for cookie in sess.cookies:
                    self._cookies[cookie.name] = cookie.value
        except Exception:
            pass
        if saved_token:
            self._cookies["token"] = saved_token
            self.jwt_token = saved_token

    def _browser_get_headers(self) -> Dict[str, str]:
        headers = {
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "accept-language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
            "sec-ch-ua": '"Chromium";v="146", "Not-A.Brand";v="24", "Google Chrome";v="146"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Windows"',
            "sec-fetch-dest": "document",
            "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none",
            "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
            "user-agent": self.user_agent,
        }
        if self._cookies:
            headers["cookie"] = self._cookie_header()
        return headers

    def _request_get(self, url: str, *, quiet: bool = True):
        last_err = ""
        headers = self._browser_get_headers()
        for _ in range(3):
            try:
                with self._request_lock:
                    r = self._curl_session.get(
                        url,
                        headers=headers,
                        timeout=REQUEST_TIMEOUT,
                        allow_redirects=True,
                    )
                return r, ""
            except Exception as e:
                last_err = str(e)
                if not quiet:
                    self._log(f"   Ошибка GET {url}: {e}")
                self._refresh_clients()
        return None, last_err

    def _bootstrap_guard_cookies(self) -> bool:
        """Legacy guard-cookie bootstrap is disabled: bot works through token."""
        return False
        if False:
            return True
        if not self.proxy:
            return False
        self._log("   Guard-cookie bootstrap disabled; using token only.", force=True)
        for url in ("https://playerok.com/", "https://playerok.com/profile/"):
            r, _ = self._request_get(url)
            if r:
                self._merge_cookies_from_response(r)
                if self._is_bot_check(r.text or ""):
                    time.sleep(1.5)
                    r2, _ = self._request_get(url)
                    if r2:
                        self._merge_cookies_from_response(r2)
            if False:
                self._log("   Guard cookie received.", force=True)
                return True
        return False

    def _request_post(self, headers: Dict[str, str], payload: dict, *, quiet: bool = False):
        last_err = ""
        for _ in range(3):
            try:
                with self._request_lock:
                    if self._transport == "curl_cffi":
                        r = self._curl_session.post(
                            GRAPHQL_URL,
                            headers=headers,
                            json=payload,
                            timeout=REQUEST_TIMEOUT,
                        )
                    else:
                        r = self._curl_session.post(
                            GRAPHQL_URL,
                            headers=headers,
                            json=payload,
                            timeout=REQUEST_TIMEOUT,
                        )
                return r, ""
            except Exception as e:
                last_err = str(e)
                if not quiet:
                    self._log(f"   Ошибка запроса: {e}")
                self._refresh_clients()
        return None, last_err

    def _parse_response(
        self,
        r,
        *,
        quiet: bool = False,
        net_err: str = "",
    ) -> Tuple[Optional[dict], str]:
        if r is None:
            msg = f"Сетевая ошибка: {net_err or 'нет ответа'}"
            self.last_error = msg
            return None, msg

        if self._is_bot_check(r.text):
            msg = (
                "PlayerOK returned a protection page. Check that token is fresh "
                "and the proxy can open PlayerOK."
            )
            self.last_error = msg
            if not quiet:
                self._log(f"   {msg}", force=True)
            return None, msg

        data = None
        if r.text:
            try:
                data = r.json()
            except ValueError:
                pass

        if r.status_code != 200:
            err_msg = ""
            if data and data.get("errors"):
                err_msg = data["errors"][0].get("message", "")
            msg = err_msg or f"HTTP {r.status_code}"
            self.last_error = msg
            if not quiet:
                self._log(f"   HTTP {r.status_code}: {err_msg or r.text[:200]}")
            return data, msg

        if data and data.get("errors"):
            msg = data["errors"][0].get("message", str(data["errors"]))
            self.last_error = msg
            if not quiet:
                self._log(f"   GraphQL: {msg}")
            return data, msg

        self.last_error = ""
        return data, ""

    def _gql_post(self, operation: str, variables: dict, query: str, *, quiet: bool = False) -> Optional[dict]:
        payload = {"operationName": operation, "variables": variables, "query": query}
        headers = {**self._base_headers(operation), "accept": "*/*"}
        r, net_err = self._request_post(headers, payload, quiet=quiet)
        data, _ = self._parse_response(r, quiet=quiet, net_err=net_err)
        return data

    def _gql_persisted_fallback(self, operation: str, variables: dict, hash_key: str, msg: str) -> Optional[dict]:
        fallback = FULL_QUERIES.get(hash_key)
        if not fallback:
            return None
        if msg == "PersistedQueryNotFound" or "was not provided" in msg:
            return self._gql_post(operation, variables, fallback, quiet=True)
        return None

    def _gql_get_persisted(self, operation: str, variables: dict, hash_key: str) -> Optional[dict]:
        """Persisted query через POST (variables — dict, не JSON-строка в URL)."""
        payload = {
            "operationName": operation,
            "variables": variables,
            "extensions": {
                "persistedQuery": {"version": 1, "sha256Hash": PERSISTED[hash_key]}
            },
        }
        headers = {**self._base_headers(operation), "accept": "*/*"}
        r, net_err = self._request_post(headers, payload, quiet=False)
        data, err_msg = self._parse_response(r, quiet=False, net_err=net_err)
        if data and data.get("errors"):
            msg = data["errors"][0].get("message", "")
            retried = self._gql_persisted_fallback(operation, variables, hash_key, msg)
            if retried:
                return retried
            self._log(f"   GraphQL: {msg or data['errors']}", force=True)
            return data
        if err_msg and not data:
            self._log(f"   {err_msg}", force=True)
            return None
        return data

    # ─────────────────────────────────────────────
    # АВТОРИЗАЦИЯ
    # ─────────────────────────────────────────────

    def login_to_playerok(self) -> bool:
        """Авторизация: JWT/token из Header String."""
        if not self._cookies:
            self.last_error = "Не задан JWT в настройках"
            self._log(f"❌ {self.last_error}", force=True)
            return False

        if self.jwt_token:
            self._log("🔐 Авторизация через JWT...", force=True)
        else:
            self._log("🔐 Авторизация через cookies...", force=True)

        data = self._gql_post("viewer", {}, QUERY_VIEWER)
        if not data:
            detail = self.last_error or "нет ответа от GraphQL"
            self._log(f"❌ Не удалось авторизоваться: {detail}", force=True)
            if not self.proxy:
                self._log("   Укажите HTTP-прокси (формат: user:pass@ip:port)", force=True)
            return False

        viewer = data.get("data", {}).get("viewer") or {}
        self.user_id = viewer.get("id")
        self.username = viewer.get("username")

        if not self.username:
            self.last_error = "JWT истёк или неверный — обновите токен в настройках"
            self._log(f"❌ {self.last_error}", force=True)
            return False

        self.last_error = ""
        self._log(f"✅ Авторизован: {self.username} (id: {self.user_id})", force=True)
        return True

    # ─────────────────────────────────────────────
    # СДЕЛКИ (ЗАКАЗЫ)
    # ─────────────────────────────────────────────

    def get_new_orders(self, *, quiet: bool = True) -> List[Dict[str, Any]]:
        """Получить оплаченные сделки (статус PAID — «Выполнение»)."""
        if not self.user_id:
            if not quiet:
                self._log("❌ Не авторизован", force=True)
            return []

        orders = []
        after_cursor = None

        while True:
            variables = {
                "pagination": {"first": 24, "after": after_cursor},
                "filter": {
                    "userId": self.user_id,
                    "direction": "OUT",
                    "status": ["PAID"],
                },
                "showForbiddenImage": True,
            }
            data = self._gql_get_persisted("deals", variables, "deals")
            if not data:
                break

            deals = data.get("data", {}).get("deals", {})
            edges = deals.get("edges", [])

            for edge in edges:
                node = edge.get("node", {})
                if node.get("status") == "PAID":
                    orders.append(self._parse_deal(node))

            page_info = deals.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                break
            after_cursor = page_info.get("endCursor")

        if orders and not quiet:
            self._log(f"📦 Новых заказов: {len(orders)}", force=True)
        return orders

    def _parse_deal(self, deal: dict) -> Dict[str, Any]:
        item = deal.get("item") or {}
        buyer = deal.get("user") or {}
        chat = deal.get("chat") or {}

        quantity = "1"
        for field in item.get("dataFields") or []:
            label = (field.get("label") or "").lower()
            if any(k in label for k in ("кол", "quantity", "amount", "шт")):
                quantity = str(field.get("value") or "1")
                break

        return {
            "id": str(deal.get("id", "")),
            "seller": buyer.get("username", "N/A"),
            "service": item.get("name", "N/A"),
            "price": str(item.get("price", "N/A")),
            "quantity": quantity,
            "status": "Выполнение",
            "chat_id": chat.get("id"),
            "buyer_username": buyer.get("username"),
            "item_id": item.get("id"),
        }

    def get_deal(self, deal_id: str) -> Optional[dict]:
        """Получить одну сделку по ID."""
        if not deal_id:
            return None
        variables = {"id": deal_id, "hasSupportAccess": False, "showForbiddenImage": True}
        data = self._gql_post("deal", variables, QUERY_DEAL, quiet=True)
        if data and not data.get("errors"):
            deal = data.get("data", {}).get("deal")
            if deal:
                return deal
        data = self._gql_get_persisted("deal", variables, "deal")
        if data and not data.get("errors"):
            return data.get("data", {}).get("deal")
        return None

    def get_deal_status(self, deal_id: str) -> Optional[str]:
        deal = self.get_deal(deal_id)
        if deal:
            return (deal.get("status") or "").upper()
        return None

    def get_deal_testimonial(self, deal_id: str) -> Optional[dict]:
        """Отзыв покупателя по сделке (rating 1-5, text)."""
        deal = self.get_deal(deal_id)
        if not deal:
            return None
        testimonial = deal.get("testimonial")
        if not testimonial or not testimonial.get("rating"):
            return None
        try:
            rating = int(testimonial.get("rating", 0))
        except (TypeError, ValueError):
            return None
        return {
            "rating": rating,
            "text": testimonial.get("text") or "",
            "created_at": testimonial.get("createdAt") or "",
        }

    def wait_for_deal_finished(
        self,
        deal_id: str,
        *,
        timeout: float = 180.0,
        interval: float = 8.0,
    ) -> bool:
        """Ждёт CONFIRMED / CONFIRMED_AUTOMATICALLY — publishItem до этого не работает."""
        if not deal_id:
            return True
        deadline = time.time() + timeout
        last_status = ""
        while time.time() < deadline:
            status = self.get_deal_status(deal_id) or ""
            if status != last_status:
                last_status = status
                self._log(f"   📋 Сделка #{deal_id[:8]}: {status}", force=True)
            if status in DEAL_FINISHED_STATUSES or status in (
                "CONFIRMED", "CONFIRMED_AUTOMATICALLY",
            ):
                return True
            time.sleep(min(interval, max(0, deadline - time.time())))
        self._log(
            f"   ⏳ Сделка #{deal_id[:8]} всё ещё {last_status or '?'} — ждём подтверждения",
            force=True,
        )
        return False

    def get_item_delivery_content(self, deal_id: str) -> str:
        """Текст автовыдачи из сделки (для {{ITEM_SENT}})."""
        deal = self.get_deal(deal_id)
        if not deal:
            return ""
        item = deal.get("item") or {}
        parts: List[str] = []

        comment = (item.get("comment") or "").strip()
        if comment:
            parts.append(comment)

        for field in item.get("dataFields") or []:
            val = field.get("value")
            if not val or not str(val).strip():
                continue
            label = (field.get("label") or "").strip()
            if field.get("copyable") or label:
                parts.append(f"{label}: {val}" if label else str(val))
            else:
                parts.append(str(val))

        for field in deal.get("obtainingFields") or []:
            val = field.get("value")
            if val and str(val).strip():
                parts.append(str(val))

        if not parts:
            desc = (item.get("description") or "").strip()
            if desc and len(desc) < 2000:
                parts.append(desc)

        seen = set()
        unique = []
        for p in parts:
            p = p.strip()
            if p and p not in seen:
                seen.add(p)
                unique.append(p)
        return "\n\n".join(unique)

    def confirm_order(self, order_id: str) -> bool:
        """Подтвердить выполнение сделки (статус SENT — товар отправлен)."""
        self._log(f"✔️ Подтверждение заказа #{order_id}...")
        data = self._gql_post(
            "updateDeal",
            {"input": {"id": order_id, "status": "SENT"}},
            QUERY_UPDATE_DEAL,
        )
        if data and data.get("data", {}).get("updateDeal"):
            self._log(f"✅ Заказ #{order_id} подтверждён!")
            self.last_error = ""
            return True
        err = ""
        if data and data.get("errors"):
            err = data["errors"][0].get("message", "")
        self.last_error = err or "updateDeal вернул пустой ответ"
        self._log(f"⚠️  Не удалось подтвердить заказ #{order_id}: {self.last_error}", force=True)
        return False

    # ─────────────────────────────────────────────
    # ЧАТ
    # ─────────────────────────────────────────────

    def send_chat_message(self, chat_id: str, text: str) -> bool:
        """Отправить сообщение в чат сделки."""
        if not chat_id:
            self._log("❌ chat_id не указан", force=True)
            return False

        data = self._gql_post(
            "createChatMessage",
            {"input": {"chatId": chat_id, "text": text}},
            QUERY_SEND_MESSAGE,
        )
        if data and data.get("data", {}).get("createChatMessage"):
            self._log(f"✅ Сообщение отправлено в чат {chat_id}")
            return True
        self._log("❌ Не удалось отправить сообщение", force=True)
        return False

    def get_chat_messages(self, chat_id: str, count: int = 24) -> List[dict]:
        """Получить сообщения чата."""
        if not chat_id:
            return []

        messages = []
        after_cursor = None

        while len(messages) < count:
            variables = {
                "pagination": {"first": min(24, count - len(messages)), "after": after_cursor},
                "filter": {"chatId": chat_id},
            }
            data = self._gql_get_persisted("chatMessages", variables, "chatMessages")
            if not data:
                break

            block = data.get("data", {}).get("chatMessages", {})
            edges = block.get("edges", [])

            for edge in edges:
                node = edge.get("node", {})
                if node:
                    messages.append(node)

            page_info = block.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                break
            after_cursor = page_info.get("endCursor")

        return messages

    def find_buyer_link(
        self, chat_id: str, after_time: Optional[str] = None
    ) -> Optional[str]:
        """Найти ссылку в сообщениях покупателя (не наших).

        Если указан after_time (ISO-строка createdAt), учитываются только
        сообщения покупателя, отправленные после этого момента.
        """
        messages = self.get_chat_messages(chat_id, count=50)

        for msg in reversed(messages):
            user = msg.get("user") or {}
            if user.get("id") == self.user_id:
                continue

            if after_time:
                after_dt = _parse_chat_timestamp(after_time)
                msg_dt = _parse_chat_timestamp(msg.get("createdAt"))
                if after_dt:
                    if not msg_dt or msg_dt <= after_dt:
                        continue

            text = msg.get("text") or ""
            link = extract_link_from_text(text)
            if link:
                return link

            for att in msg.get("attachments") or []:
                for field in ("url", "link", "fileUrl"):
                    link = extract_link_from_text(att.get(field) or "")
                    if link:
                        return link

        return None

    def find_order_id_request(
        self, chat_id: str, last_msg_id: Optional[str] = None
    ) -> Optional[str]:
        """Найти запрос номера заказа от покупателя. Возвращает id сообщения."""
        messages = self.get_chat_messages(chat_id, count=20)

        for msg in reversed(messages):
            user = msg.get("user") or {}
            if user.get("id") == self.user_id:
                continue

            msg_id = str(msg.get("id", ""))
            if last_msg_id and msg_id == last_msg_id:
                break

            text = (msg.get("text") or "").strip()
            if ORDER_ID_CMD_PATTERN.match(text):
                return msg_id

        return None

    def find_refill_request(
        self, chat_id: str, order_id: str, last_msg_id: Optional[str] = None
    ) -> Optional[str]:
        """Найти запрос refill от покупателя. Возвращает id сообщения."""
        messages = self.get_chat_messages(chat_id, count=30)

        for msg in reversed(messages):
            user = msg.get("user") or {}
            if user.get("id") == self.user_id:
                continue

            msg_id = str(msg.get("id", ""))
            if last_msg_id and msg_id == last_msg_id:
                break

            text = msg.get("text") or ""
            match = REFILL_PATTERN.search(text)
            if match and match.group(1).lower().startswith(order_id[:8].lower()):
                return msg_id
            if match and order_id.lower() in match.group(1).lower():
                return msg_id
            if f"#{order_id}" in text.lower() or order_id in text:
                if "refil" in text.lower() or "рефил" in text.lower() or "дозаказ" in text.lower():
                    return msg_id

        return None

    def get_chat_id_for_deal(self, deal_id: str) -> Optional[str]:
        """Получить chat_id по ID сделки."""
        deal = self.get_deal(deal_id)
        if deal:
            chat = deal.get("chat") or {}
            return chat.get("id")
        return None

    def get_chats(self, limit: int = 20) -> List[dict]:
        """Список чатов аккаунта."""
        if not self.user_id:
            return []

        chats = []
        after_cursor = None

        while len(chats) < limit:
            variables = {
                "pagination": {"first": min(10, limit - len(chats)), "after": after_cursor},
                "filter": {"userId": self.user_id},
            }
            data = self._gql_get_persisted("chats", variables, "chats")
            if not data:
                if not chats:
                    chats = self._get_chats_via_deals(limit)
                break

            block = data.get("data", {}).get("chats", {})
            for edge in block.get("edges", []):
                node = edge.get("node", {})
                if node:
                    chats.append(node)

            page_info = block.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                break
            after_cursor = page_info.get("endCursor")

        return chats

    def _get_chats_via_deals(self, limit: int = 20) -> List[dict]:
        """Запасной способ: чаты из последних сделок."""
        if not self.user_id:
            return []

        seen = set()
        chats = []
        after_cursor = None
        deal_checks = 0
        max_deal_checks = 15

        while len(chats) < limit and deal_checks < max_deal_checks:
            variables = {
                "pagination": {"first": min(24, limit - len(chats)), "after": after_cursor},
                "filter": {"userId": self.user_id, "direction": "OUT"},
                "showForbiddenImage": True,
            }
            data = self._gql_get_persisted("deals", variables, "deals")
            if not data:
                break

            block = data.get("data", {}).get("deals", {})
            for edge in block.get("edges", []):
                deal = edge.get("node", {})
                deal_id = deal.get("id")
                if not deal_id:
                    continue
                full = self.get_deal(deal_id)
                deal_checks += 1
                chat = (full.get("chat") if full else None) or {}
                chat_id = chat.get("id")
                if not chat_id or chat_id in seen:
                    continue
                seen.add(chat_id)
                buyer = deal.get("user") or {}
                item = deal.get("item") or {}
                chats.append({
                    "id": chat_id,
                    "unreadMessagesCounter": 0,
                    "participants": [{"id": buyer.get("id"), "username": buyer.get("username", "?")}],
                    "lastMessage": {
                        "text": f"Сделка: {item.get('name', '?')} ({deal.get('status', '?')})",
                        "createdAt": "",
                        "user": buyer,
                    },
                })
                if len(chats) >= limit:
                    break

            page_info = block.get("pageInfo", {})
            if not page_info.get("hasNextPage"):
                break
            after_cursor = page_info.get("endCursor")

        return chats

    def format_chat_preview(self, chat: dict) -> str:
        """Краткое описание чата для Telegram."""
        chat_id = chat.get("id", "?")
        participants = chat.get("participants") or []
        names = [p.get("username", "?") for p in participants if p.get("id") != self.user_id]
        partner = html.escape(names[0] if names else "Неизвестно")
        unread = chat.get("unreadMessagesCounter", 0)
        last = chat.get("lastMessage") or {}
        text = html.escape((last.get("text") or "—")[:80])
        cid = html.escape(str(chat_id))
        return f"💬 {partner} | непрочит.: {unread}\n📝 {text}\n🆔 <code>{cid}</code>"

    @staticmethod
    def _parse_item_price(item_price: Any) -> int:
        if item_price is None:
            return 0
        if isinstance(item_price, (int, float)):
            return int(item_price)
        text = str(item_price).replace("₽", "").replace(",", ".").strip()
        match = re.search(r"(\d+(?:\.\d+)?)", text)
        if not match:
            return 0
        try:
            return int(float(match.group(1)))
        except ValueError:
            return 0

    def get_item_info(self, item_id: str, deal_id: str = None) -> Optional[dict]:
        """Статус товара для перевыставления."""
        if not item_id:
            return None

        if deal_id:
            deal = self.get_deal(deal_id)
            item = (deal or {}).get("item") or {}
            if item.get("id") == item_id and item.get("status"):
                if not item.get("slug"):
                    full = self._fetch_item_record(item_id)
                    if full:
                        item = {**full, **item}
                return item

        data = self._gql_post(
            "item",
            {"id": item_id},
            QUERY_ITEM,
            quiet=True,
        )
        if data:
            item = (data.get("data") or {}).get("item")
            if item:
                return item

        return self._find_item_in_list(item_id)

    def _fetch_item_record(self, item_id: str) -> Optional[dict]:
        data = self._gql_post(
            "item",
            {"id": item_id},
            QUERY_ITEM,
            quiet=True,
        )
        if not data:
            return None
        return (data.get("data") or {}).get("item")

    def _session_cookies_dict(self) -> Dict[str, str]:
        return dict(self._cookies)

    def _find_item_in_list(self, item_id: str) -> Optional[dict]:
        """Запасной поиск товара в списке лотов."""
        if not self.user_id:
            return None
        status_groups = (
            ["SOLD", "EXPIRED", "DRAFT", "DECLINED", "BLOCKED"],
            ["APPROVED"],
        )
        for statuses in status_groups:
            variables = {
                "pagination": {"first": 50},
                "filter": {"userId": self.user_id, "status": statuses},
            }
            data = self._gql_get_persisted("items", variables, "items")
            if not data:
                continue
            for edge in (data.get("data", {}).get("items", {}).get("edges") or []):
                node = edge.get("node") or {}
                if node.get("id") == item_id:
                    return node
        return None

    def get_my_items(
        self,
        statuses: Optional[List[str]] = None,
        *,
        count: int = 24,
    ) -> List[dict]:
        """Список своих товаров по статусам (SOLD, EXPIRED, APPROVED, …)."""
        if not self.user_id:
            return []
        status_list = list(statuses or ["APPROVED"])
        items: List[dict] = []
        after_cursor = None

        while len(items) < count:
            variables = {
                "pagination": {"first": min(24, count - len(items)), "after": after_cursor},
                "filter": {"userId": self.user_id, "status": status_list},
            }
            data = self._gql_get_persisted("items", variables, "items")
            if not data:
                break

            block = data.get("data", {}).get("items", {})
            for edge in block.get("edges") or []:
                node = edge.get("node") or {}
                if node:
                    items.append(node)
                    if len(items) >= count:
                        break

            page_info = block.get("pageInfo") or {}
            if not page_info.get("hasNextPage") or len(items) >= count:
                break
            after_cursor = page_info.get("endCursor")

        return items[:count]

    def find_sold_item_by_name(
        self,
        name: str,
        *,
        retries: int = 3,
        delay: float = 4.0,
    ) -> Optional[dict]:
        """Найти проданный товар по точному названию (как playerok-universal)."""
        target = (name or "").strip()
        if not target:
            return None
        for attempt in range(max(1, retries)):
            for item in self.get_my_items(statuses=["SOLD"], count=24):
                if (item.get("name") or "").strip() == target:
                    return item
            if attempt < retries - 1:
                time.sleep(delay)
        return None

    def wait_for_item_relistable(
        self,
        item_id: str,
        deal_id: str = None,
        *,
        timeout: float = 45.0,
        interval: float = 6.0,
    ) -> str:
        """
        Ждёт SOLD / mayBePublished. Возвращает: ready | already_listed | timeout
        """
        deadline = time.time() + timeout
        attempt = 0
        logged_wait = False
        deal_status = (self.get_deal_status(deal_id) or "").upper() if deal_id else ""

        while time.time() < deadline:
            info = self.get_item_info(item_id, deal_id)
            attempt += 1
            if info:
                status = (info.get("status") or "").upper()
                may_publish = info.get("mayBePublished")
                name = (info.get("name") or item_id)[:40]

                if status == "SOLD" and may_publish is not True:
                    if deal_status == "ROLLED_BACK":
                        self._log(
                            "   ✅ ROLLED_BACK + SOLD — перевыставляем (mayBePublished не нужен)",
                            force=True,
                        )
                        return "ready"
                    if not logged_wait:
                        self._log(
                            f"   ⏳ SOLD, ждём mayBePublished (сейчас {may_publish})…",
                            force=True,
                        )
                        logged_wait = True
                elif status in RELISTABLE_STATUSES or may_publish is True:
                    self._log(
                        f"   ✅ Товар готов: {status}, mayBePublished={may_publish}",
                        force=True,
                    )
                    return "ready"

                if status == "APPROVED":
                    if not logged_wait:
                        self._log(
                            f"   ⏳ «{name}» активен ({status}), ждём завершения сделки...",
                            force=True,
                        )
                        logged_wait = True

            wait = min(interval, deadline - time.time())
            if wait <= 0:
                break
            time.sleep(wait)

        info = self.get_item_info(item_id, deal_id)
        if info:
            status = (info.get("status") or "").upper()
            if status == "APPROVED":
                self._log(
                    "   ℹ️ Товар остаётся активным (автовыдача) — перевыставление не требуется",
                    force=True,
                )
                return "already_listed"
            if status in RELISTABLE_STATUSES:
                self._log(
                    f"   ⚠️ Таймаут mayBePublished — пробуем перевыставление ({status})",
                    force=True,
                )
                return "ready"
        return "timeout"

    def get_item_priority_statuses(self, item_id: str, item_price: Any) -> List[dict]:
        """Доступные варианты выставления: бесплатно / с продвижением."""
        if not item_id:
            return []
        price = self._parse_item_price(item_price)
        variables = {"itemId": item_id, "price": price}
        data = self._gql_get_persisted("itemPriorityStatuses", variables, "itemPriorityStatuses")
        if not data:
            return []
        statuses = data.get("data", {}).get("itemPriorityStatuses") or []
        return statuses if isinstance(statuses, list) else []

    @staticmethod
    def select_priority_statuses(statuses: List[dict], mode: str = "free") -> List[str]:
        """Список ID статусов для попыток publishItem (сначала предпочтительный)."""
        if not statuses:
            return []

        mode = mode if mode in RELIST_MODES else "auto"

        def _price(status: dict) -> float:
            try:
                return float(status.get("price") or 0)
            except (TypeError, ValueError):
                return 0.0

        def _name(status: dict) -> str:
            return (status.get("name") or status.get("label") or "").lower()

        free_kw = ("обычн", "бесплат", "regular", "free", "стандарт")
        paid_kw = ("премиум", "premium", "продвиж", "boost")

        free = [s for s in statuses if _price(s) == 0 or any(k in _name(s) for k in free_kw)]
        paid = [s for s in statuses if _price(s) > 0 or any(k in _name(s) for k in paid_kw)]

        if mode == "free":
            ordered = free + [s for s in paid if s not in free]
        elif mode == "promotion":
            ordered = paid + [s for s in free if s not in paid]
        else:
            ordered = free + paid

        seen = set()
        ids = []
        for s in (ordered or statuses):
            sid = s.get("id")
            if sid and sid not in seen:
                seen.add(sid)
                ids.append(str(sid))
        return ids

    @staticmethod
    def select_priority_status(statuses: List[dict], mode: str = "free") -> Optional[str]:
        ids = PlayerokParser.select_priority_statuses(statuses, mode)
        return ids[0] if ids else None

    def estimate_relist_premium_fee(
        self, item_id: str, item_price: Any, priority_mode: str = "free"
    ) -> float:
        """Стоимость premium-выставления для расчёта прибыли."""
        if not item_id:
            return 0.0
        mode = priority_mode if priority_mode in RELIST_MODES else "free"
        if mode in ("free", "skip"):
            return 0.0

        statuses = self.get_item_priority_statuses(item_id, item_price)
        if not statuses:
            return 0.0

        def _price(status: dict) -> float:
            try:
                return float(status.get("price") or 0)
            except (TypeError, ValueError):
                return 0.0

        def _name(status: dict) -> str:
            return (status.get("name") or status.get("label") or "").lower()

        free_kw = ("обычн", "бесплат", "regular", "free", "стандарт")
        paid_kw = ("премиум", "premium", "продвиж", "boost")
        free = [s for s in statuses if _price(s) == 0 or any(k in _name(s) for k in free_kw)]
        paid = [s for s in statuses if _price(s) > 0 or any(k in _name(s) for k in paid_kw)]

        if mode == "promotion":
            if paid:
                return max(_price(s) for s in paid)
            return 0.0

        if mode == "auto":
            if free:
                return 0.0
            if paid:
                return max(_price(s) for s in paid)
        return 0.0

    def _publish_with_status(self, item_id: str, status_id: str) -> Tuple[bool, str]:
        """Один вызов publishItem."""
        data = self._gql_post(
            "publishItem",
            {
                "input": {
                    "itemId": item_id,
                    "priorityStatuses": [status_id],
                    "transactionProviderId": "LOCAL",
                }
            },
            QUERY_PUBLISH_ITEM,
        )
        payload = (data.get("data") if data else None) or {}
        if payload.get("publishItem"):
            return True, ""
        err = ""
        if data and data.get("errors"):
            err = data["errors"][0].get("message", "")
        return False, err or "publishItem вернул пустой ответ"

    def _publish_item_once(
        self,
        item_id: str,
        priority_mode: str,
        item_price: Any,
    ) -> bool:
        if not item_price or str(item_price) in ("N/A", "", "None"):
            info = self.get_item_info(item_id)
            if info:
                item_price = info.get("price") or info.get("rawPrice") or item_price

        statuses = self.get_item_priority_statuses(item_id, item_price)
        status_ids = self.select_priority_statuses(statuses, priority_mode)
        if not status_ids:
            status_ids = [PRIORITY_STATUS_ID]

        last_err = ""
        for status_id in status_ids:
            ok, err = self._publish_with_status(item_id, status_id)
            if ok:
                self._log(
                    f"✅ Товар {item_id[:8]}… перевыставлен ({priority_mode})",
                    force=True,
                )
                self.last_error = ""
                return True

            last_err = err or last_err
            err_lower = (err or "").lower()
            if "429" in err_lower or "слишком много" in err_lower:
                self._log("   ⏳ Rate limit — пауза 45с...", force=True)
                time.sleep(45)
                ok, err = self._publish_with_status(item_id, status_id)
                if ok:
                    self.last_error = ""
                    return True
                last_err = err or last_err

        self.last_error = last_err
        self._log(f"⚠️  publishItem: {last_err}", force=True)
        return False

    def _browser_relist_fallback(
        self,
        item_id: str,
        priority_mode: str,
        deal_id: str = None,
    ) -> bool:
        if not self.jwt_token:
            return False
        info = self.get_item_info(item_id, deal_id)
        slug = (info or {}).get("slug")
        if not slug and not deal_id:
            self._log("   ⚠️ Browser fallback: нет slug и deal_id", force=True)
            return False
        try:
            from playerok_browser import browser_relist_item
            chat_id = self.get_chat_id_for_deal(deal_id) if deal_id else None
            self._log("   🌐 Пробуем перевыставление через браузер...", force=True)
            ok, msg = browser_relist_item(
                self.jwt_token,
                slug or "",
                "promotion" if priority_mode == "promotion" else "free",
                deal_id=deal_id,
                chat_id=chat_id,
                username=self.username or "",
                item_id=item_id,
                proxy=self.proxy,
                headless=True,
                extra_cookies=self._session_cookies_dict(),
            )
            if ok:
                self._log(f"   ✅ {msg}", force=True)
                self.last_error = ""
                return True
            self.last_error = msg
            self._log(f"   ⚠️ Browser: {msg}", force=True)
        except Exception as e:
            self.last_error = str(e)
            self._log(f"   ⚠️ Browser fallback: {e}", force=True)
        return False

    def refill_item(
        self,
        item_id: str,
        priority_mode: str = "free",
        item_price: Any = None,
        deal_id: str = None,
        *,
        wait_timeout: float = 180.0,
        use_browser_fallback: bool = True,
        skip_deal_wait: bool = False,
    ) -> bool:
        """Перевыставить товар после продажи."""
        if not item_id:
            self.last_error = "item_id не указан"
            return False

        was_quiet = self.quiet
        self.quiet = True
        try:
            if deal_id and not skip_deal_wait and not self.wait_for_deal_finished(
                deal_id, timeout=wait_timeout
            ):
                self.last_error = "сделка не подтверждена — перевыставление отложено"
                return False
            wait_result = self.wait_for_item_relistable(
                item_id, deal_id, timeout=120,
            )
        finally:
            self.quiet = was_quiet

        if wait_result == "already_listed":
            self._log(f"✅ Товар {item_id[:8]}… уже активен — OK", force=True)
            self.last_error = ""
            return True

        deal_status = (self.get_deal_status(deal_id) or "").upper() if deal_id else ""
        if deal_status == "ROLLED_BACK" and use_browser_fallback:
            if self._browser_relist_fallback(item_id, priority_mode, deal_id):
                return True

        if self._publish_item_once(item_id, priority_mode, item_price):
            return True

        err = (self.last_error or "").lower()
        info = self.get_item_info(item_id, deal_id)
        if info and (info.get("status") or "").upper() == "APPROVED":
            self._log("   ℹ️ Товар уже APPROVED", force=True)
            self.last_error = ""
            return True

        if use_browser_fallback and "429" not in err:
            if self._browser_relist_fallback(item_id, priority_mode, deal_id):
                return True

        return False

    def increase_item_priority(self, item_id: str, priority_status_id: str) -> bool:
        """Поднять товар (PREMIUM bump) — playerok-universal."""
        if not item_id or not priority_status_id:
            self.last_error = "item_id или priority_status_id не указан"
            return False
        data = self._gql_post(
            "increaseItemPriorityStatus",
            {
                "input": {
                    "itemId": item_id,
                    "priorityStatuses": [priority_status_id],
                    "transactionProviderId": "LOCAL",
                    "transactionProviderData": {"paymentMethodId": None},
                }
            },
            QUERY_INCREASE_PRIORITY,
        )
        payload = (data.get("data") if data else None) or {}
        if payload.get("increaseItemPriorityStatus"):
            self.last_error = ""
            return True
        err = ""
        if data and data.get("errors"):
            err = data["errors"][0].get("message", "")
        self.last_error = err or "increaseItemPriorityStatus вернул пустой ответ"
        return False

    def bump_item(self, item_id: str, item_price: Any = None) -> bool:
        """Поднять PREMIUM-товар на 1-е место."""
        if not item_price:
            info = self.get_item_info(item_id)
            if info:
                item_price = info.get("price") or info.get("rawPrice")
        statuses = self.get_item_priority_statuses(item_id, item_price)
        paid = [
            s for s in statuses
            if float(s.get("price") or 0) > 0
            or "premium" in (s.get("name") or s.get("label") or "").lower()
            or "премиум" in (s.get("name") or s.get("label") or "").lower()
        ]
        if not paid:
            self.last_error = "PREMIUM статус не найден"
            return False
        time.sleep(0.5)
        return self.increase_item_priority(item_id, str(paid[0].get("id")))

    def close(self):
        if self._curl_session:
            try:
                self._curl_session.close()
            except Exception:
                pass
        if self._tls_client:
            try:
                self._tls_client.close()
            except Exception:
                pass
        self._log("✅ Соединение закрыто")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close()
