#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Интерактивная первичная настройка PLRK Bot (как playerok-universal).
Запуск: python setup_cli.py
"""

import argparse
import re
import sys

try:
    from colorama import Fore, init as colorama_init
    colorama_init()
except ImportError:
    class Fore:
        WHITE = LIGHTWHITE_EX = LIGHTYELLOW_EX = LIGHTRED_EX = LIGHTBLUE_EX = ""
        YELLOW = CYAN = LIGHTMAGENTA_EX = ""


from auth_utils import is_cookies_valid, is_token_valid, is_user_agent_valid
from config_manager import ConfigManager
from playerok_parser import PlayerokParser
from proxy_utils import check_proxy_working, is_proxy_valid, is_proxy_working, normalize_proxy_input


def _prompt(label: str, example: str = "") -> str:
    if example:
        print(f"\n  · Пример: {Fore.WHITE}{example}")
    return input(f"  {Fore.WHITE}→ {Fore.LIGHTWHITE_EX}").strip()


def _is_tg_token_valid(token: str) -> bool:
    return bool(re.match(r"^\d{7,12}:[A-Za-z0-9_-]{35}$", token or ""))


def _is_configured(cm: ConfigManager) -> bool:
    return bool(cm.get("telegram", "bot_token", default=""))


def configure(cm: ConfigManager | None = None) -> bool:
    cm = cm or ConfigManager("config.json")
    cfg = cm.config

    print(
        f"\n{Fore.LIGHTYELLOW_EX}┌────┤ PLRK Bot — первичная настройка ├──────────────────────┐{Fore.WHITE}"
    )

    # ── Режим подключения ──
    while True:
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Способ подключения к Playerok ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  {Fore.CYAN}1{Fore.WHITE} — HTTP-прокси (рекомендуется на сервере/VPS)"
            f"\n  {Fore.CYAN}2{Fore.WHITE} — VPN (системный VPN на ПК, прокси не нужен)"
            f"\n\n  {Fore.LIGHTWHITE_EX}· Текущий: {Fore.WHITE}{cfg['settings'].get('connection_mode', 'proxy')}"
        )
        choice = _prompt("", "1").strip() or "1"
        if choice in ("1", "proxy", "прокси"):
            cm.set("settings", "connection_mode", value="proxy")
            break
        if choice in ("2", "vpn", "впн"):
            cm.set("settings", "connection_mode", value="vpn")
            cm.set_playerok_proxies([])
            print(f"\n{Fore.YELLOW}Режим VPN: убедитесь, что VPN включён на этом компьютере.")
            break
        print(f"\n{Fore.LIGHTRED_EX}Введите 1 или 2.")

    use_proxy = cm.get_connection_mode() == "proxy"

    # ── Cookies ──
    while not (cfg.get("playerok_cookies") or cfg.get("playerok_jwt_token")):
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Cookie-данные Playerok ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  Авторизуйтесь на playerok.com и скопируйте cookies через Cookie-Editor"
            f"\n  (Export → Header String)"
        )
        raw = _prompt("", "__ddg3=...;token=eyJ...")
        if not raw:
            continue
        cookies = {
            p.split("=")[0].strip(): p.split("=")[1].strip()
            for p in raw.split(";") if p.strip() and "=" in p
        }
        token = cookies.get("token", "")
        if is_cookies_valid(raw) and is_token_valid(token):
            cm.set("playerok_cookies", value=raw)
            cm.set("playerok_jwt_token", value=token)
            cfg = cm.config
            print(f"\n{Fore.YELLOW}Cookie-данные сохранены.")
        elif raw.startswith("eyJ") and is_token_valid(raw):
            cm.set("playerok_jwt_token", value=raw)
            cfg = cm.config
            print(f"\n{Fore.YELLOW}JWT сохранён.")
        else:
            print(f"\n{Fore.LIGHTRED_EX}Некорректные cookies. Нужен token=eyJ... в Header String.")

    # ── User-Agent ──
    while not cfg["settings"].get("playerok_user_agent"):
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Юзер-агент ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  Скопируйте на https://whatmyuseragent.com"
            f"\n  {Fore.LIGHTWHITE_EX}Enter — пропустить (стандартный Chrome)"
        )
        ua = _prompt("", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)...")
        if not ua:
            break
        if is_user_agent_valid(ua):
            cm.set("settings", "playerok_user_agent", value=ua)
            cfg = cm.config
            print(f"\n{Fore.YELLOW}Юзер-агент сохранён.")
        else:
            print(f"\n{Fore.LIGHTRED_EX}Некорректный User-Agent.")

    # ── Playerok proxy ──
    if use_proxy:
        while not cm.get_playerok_proxies():
            print(
                f"\n{Fore.LIGHTYELLOW_EX}┌────┤ HTTP прокси для Playerok ├──────────────────────┐{Fore.WHITE}"
                f"\n\n  Формат: user:password@ip:port, ip:port:user:password или ip:port"
            )
            raw = _prompt("", "user:pass@host:port")
            if raw.count(":") == 3:
                ip, port, user, passwd = raw.split(":")
                raw = f"{user}:{passwd}@{ip}:{port}"
            if not raw:
                print(f"\n{Fore.LIGHTRED_EX}В режиме «прокси» нужен HTTP-прокси.")
                continue
            proxy = normalize_proxy_input(raw)
            if not is_proxy_valid(proxy):
                print(f"\n{Fore.LIGHTRED_EX}Неверный формат прокси.")
                continue
            cm.set_playerok_proxies([proxy])
            cfg = cm.config
            print(f"\n{Fore.YELLOW}Прокси сохранён.")

    # ── Telegram bot ──
    while not cfg["telegram"].get("bot_token"):
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Токен Telegram бота ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  Создайте у @BotFather"
        )
        token = _prompt("", "1234567890:AAH...")
        if _is_tg_token_valid(token):
            cm.set("telegram", "bot_token", value=token)
            cfg = cm.config
            print(f"\n{Fore.YELLOW}Токен Telegram сохранён.")
        else:
            print(f"\n{Fore.LIGHTRED_EX}Неверный формат токена.")

    if "telegram_proxy" not in (cm.get("settings", default={}) or {}):
        cm.set("settings", "telegram_proxy", value="")

    print(
        f"\n{Fore.LIGHTYELLOW_EX}┌────┤ HTTP прокси для Telegram ├──────────────────────┐{Fore.WHITE}"
        f"\n\n  Нужен если Telegram заблокирован (РФ). Enter — пропустить."
    )
    raw = _prompt("", "user:pass@host:port")
    if raw.count(":") == 3:
        ip, port, user, passwd = raw.split(":")
        raw = f"{user}:{passwd}@{ip}:{port}"
    if raw:
        proxy = normalize_proxy_input(raw)
        if is_proxy_valid(proxy):
            cm.set("settings", "telegram_proxy", value=proxy)
            print(f"\n{Fore.YELLOW}Telegram-прокси сохранён.")
        else:
            print(f"\n{Fore.LIGHTRED_EX}Неверный формат прокси.")
    else:
        print(f"\n{Fore.WHITE}Прокси для Telegram пропущен.")

    # ── Admin ID ──
    if not cfg["telegram"].get("admin_ids"):
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Ваш Telegram ID (админ) ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  Узнайте у @userinfobot"
        )
        raw = _prompt("", "123456789")
        ids = [int(x.strip()) for x in raw.replace(";", ",").split(",") if x.strip().isdigit()]
        if ids:
            cm.set("telegram", "admin_ids", value=ids)
            cfg = cm.config
            print(f"\n{Fore.YELLOW}Admin ID сохранён.")

    # ── Vexboost ──
    if not cfg.get("vexboost", {}).get("api_key"):
        print(
            f"\n{Fore.LIGHTYELLOW_EX}┌────┤ Vexboost API ключ ├──────────────────────┐{Fore.WHITE}"
            f"\n\n  Enter — пропустить (можно указать позже в Telegram)"
        )
        key = _prompt("")
        if key:
            cm.set("vexboost", "api_key", value=key)
            print(f"\n{Fore.YELLOW}Vexboost ключ сохранён.")

    # ── Проверки ──
    print(f"\n{Fore.WHITE}Проверка подключений...\n")
    cfg = cm.config

    if use_proxy:
        for proxy in cm.get_playerok_proxies():
            if is_proxy_working(proxy):
                print(f"  {Fore.YELLOW}✔ Playerok прокси работает.{Fore.WHITE}")
            else:
                ok, err = check_proxy_working(proxy)
                print(f"  {Fore.LIGHTRED_EX}✘ Playerok прокси не отвечает: {err}{Fore.WHITE}")
                return False
    else:
        print(f"  {Fore.YELLOW}✔ Режим VPN — прокси не используется.{Fore.WHITE}")

    auth = cfg.get("playerok_cookies") or cfg.get("playerok_jwt_token")
    ua = cm.get_playerok_user_agent()
    proxy = cm.get_primary_connect_proxy()
    parser = PlayerokParser(cookies_dict=auth, proxy=proxy, user_agent=ua)
    try:
        if parser.login_to_playerok():
            print(f"  {Fore.YELLOW}✔ Playerok аккаунт: {parser.username}{Fore.WHITE}")
        else:
            print(f"  {Fore.LIGHTRED_EX}✘ Playerok: {parser.last_error}{Fore.WHITE}")
            return False
    finally:
        parser.close()

    tg_proxy = cfg["settings"].get("telegram_proxy") or ""
    if tg_proxy:
        if is_proxy_working(tg_proxy, "https://api.telegram.org/"):
            print(f"  {Fore.YELLOW}✔ Telegram прокси работает.{Fore.WHITE}")
        else:
            print(f"  {Fore.LIGHTRED_EX}✘ Telegram прокси не работает.{Fore.WHITE}")
            return False

    print(f"\n{Fore.YELLOW}Настройка завершена. Запустите бота: start.bat или python main.py{Fore.WHITE}\n")
    return True


def main():
    parser = argparse.ArgumentParser(description="PLRK Bot setup")
    parser.add_argument("--check-only", action="store_true", help="Exit 0 if bot_token configured")
    args = parser.parse_args()

    try:
        cm = ConfigManager("config.json")
    except Exception as e:
        print(f"❌ config.json: {e}")
        sys.exit(1)

    if args.check_only:
        sys.exit(0 if _is_configured(cm) else 1)

    if _is_configured(cm) and cm.config.get("playerok_jwt_token"):
        print("Конфиг уже заполнен. Для повторной настройки удалите нужные поля в config.json.")
        ans = input("Перезаписать настройки? [y/N]: ").strip().lower()
        if ans not in ("y", "yes", "д", "да"):
            sys.exit(0)

    ok = configure(cm)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
