#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Playerok Bot — диагностика HTTP/GraphQL подключения
"""

import sys

from auth_utils import is_cookies_valid, is_token_valid, resolve_playerok_credentials
from config_manager import ConfigManager
from playerok_parser import PlayerokParser
from proxy_utils import find_working_proxy, mask_proxy, proxy_to_url

QUERY_VIEWER = "query viewer { viewer { id username __typename } }"


class Colors:
    GREEN = '\033[92m'
    RED = '\033[91m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    RESET = '\033[0m'
    BOLD = '\033[1m'


def ok(msg): print(f"{Colors.GREEN}✅ {msg}{Colors.RESET}")
def err(msg): print(f"{Colors.RED}❌ {msg}{Colors.RESET}")
def warn(msg): print(f"{Colors.YELLOW}⚠️  {msg}{Colors.RESET}")
def info(msg): print(f"{Colors.BLUE}ℹ️  {msg}{Colors.RESET}")


def load_config():
    try:
        return ConfigManager("config.json")
    except Exception as e:
        warn(f"config.json не загружен: {e}")
        return None


def test_internet() -> bool:
    info("Проверка интернета...")
    try:
        import requests
        s = requests.Session()
        s.trust_env = False
        s.get('https://www.google.com', timeout=5)
        ok("Интернет доступен")
        return True
    except Exception as e:
        err(f"Нет интернета: {e}")
        return False


def test_playerok(proxy: str = "") -> bool:
    info("Проверка playerok.com...")
    try:
        import requests
        s = requests.Session()
        s.trust_env = False
        proxies = None
        if proxy:
            url = proxy_to_url(proxy)
            proxies = {"http": url, "https": url}
        r = s.get('https://playerok.com', timeout=15, proxies=proxies)
        ok(f"playerok.com доступен ({r.status_code})" + (f" через {mask_proxy(proxy)}" if proxy else ""))
        return True
    except Exception as e:
        err(f"playerok.com недоступен: {e}")
        return False


def test_auth(creds, proxy: str = "", user_agent: str = "") -> bool:
    info("Проверка авторизации через GraphQL (с прокси из config)...")

    if not creds:
        err("Cookies/JWT не указаны")
        return False

    if isinstance(creds, str):
        if creds.startswith("eyJ"):
            if not is_token_valid(creds):
                err("Невалидный JWT")
                return False
            ok(f"JWT формат OK ({len(creds)} символов)")
        elif not is_cookies_valid(creds):
            err("Невалидный формат cookies")
            return False
        else:
            ok(f"Cookies формат OK ({len(creds)} символов)")

    parser = PlayerokParser(cookies_dict=creds, proxy=proxy, user_agent=user_agent)
    try:
        if parser.login_to_playerok():
            ok(f"Авторизация OK: {parser.username}")
            return True
        err(parser.last_error or "Не удалось авторизоваться")
        return False
    finally:
        parser.close()


def test_deals(creds, proxy: str = "", user_agent: str = "") -> bool:
    info("Проверка получения сделок...")
    parser = PlayerokParser(cookies_dict=creds, proxy=proxy, user_agent=user_agent)
    try:
        if not parser.login_to_playerok():
            err(parser.last_error or "Авторизация не удалась")
            return False

        orders = parser.get_new_orders()
        ok(f"Получено {len(orders)} заказов в статусе PAID")

        if orders:
            deal = parser.get_deal(orders[0]["id"])
            if deal and deal.get("id"):
                ok(f"Запрос deal OK (статус: {deal.get('status', '?')})")
            else:
                err("Не удалось получить сделку через query deal")
                return False
        return True
    finally:
        parser.close()


def main():
    print(f"\n{Colors.BOLD}{Colors.BLUE}{'=' * 50}{Colors.RESET}")
    print(f"{Colors.BOLD}  Playerok Bot — HTTP диагностика{Colors.RESET}")
    print(f"{Colors.BOLD}{Colors.BLUE}{'=' * 50}{Colors.RESET}\n")

    cm = load_config()
    proxy = ""
    creds = None
    user_agent = ""
    if cm:
        creds = resolve_playerok_credentials(cm.config)
        user_agent = cm.get_playerok_user_agent()
        proxies = cm.get_playerok_connect_proxies()
        if proxies and proxies != [""]:
            working, err_msg = find_working_proxy([p for p in proxies if p])
            if working:
                proxy = working
                ok(f"Рабочий прокси из config: {mask_proxy(proxy)}")
            elif proxies[0]:
                warn(f"Прокси из config не ответили: {err_msg}")
                proxy = proxies[0]
                warn(f"Пробуем первый прокси: {mask_proxy(proxy)}")
        elif cm.get_connection_mode() == "vpn":
            info("Режим VPN — тест без прокси")
        else:
            warn("В config.json нет playerok_proxies — тест без прокси")
        if creds:
            kind = "cookies" if isinstance(creds, str) and "=" in creds and not creds.startswith("eyJ") else "JWT"
            info(f"Auth из config: {kind}")
    else:
        warn("config.json не найден — введите данные вручную")

    results = []
    results.append(test_internet())
    results.append(test_playerok(proxy))

    if not creds:
        manual = input("\nCookies Header String или JWT (Enter — пропустить): ").strip()
        if manual:
            creds = manual

    if creds:
        results.append(test_auth(creds, proxy, user_agent))
        if results[-1]:
            results.append(test_deals(creds, proxy, user_agent))

    passed = sum(results)
    print(f"\n{'=' * 50}")
    print(f"Пройдено: {passed}/{len(results)}")
    sys.exit(0 if passed == len(results) else 1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nОтменено")
        sys.exit(1)
