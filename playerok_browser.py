#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Перевыставление товара через браузер (fallback)."""

import os
import time
from typing import Dict, Optional, Tuple

from proxy_utils import proxy_to_url


def _resolve_chromedriver() -> Optional[str]:
    """Найти chromedriver.exe (webdriver-manager иногда возвращает мусорный файл)."""
    try:
        from webdriver_manager.chrome import ChromeDriverManager
        path = ChromeDriverManager().install()
    except Exception:
        return None

    if path.endswith(".exe") and os.path.isfile(path) and os.path.getsize(path) > 5_000_000:
        return path

    folder = os.path.dirname(path)
    for name in ("chromedriver.exe", "chromedriver"):
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 1_000_000:
            return candidate
    for root, _dirs, files in os.walk(folder):
        for name in files:
            if name == "chromedriver.exe":
                candidate = os.path.join(root, name)
                if os.path.getsize(candidate) > 1_000_000:
                    return candidate
    return None


def _create_driver(opts):
    from selenium import webdriver
    from selenium.webdriver.chrome.service import Service

    try:
        return webdriver.Chrome(options=opts)
    except Exception:
        path = _resolve_chromedriver()
        if not path:
            raise
        return webdriver.Chrome(service=Service(path), options=opts)


def _build_chrome_options(*, headless: bool, proxy: str = ""):
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--window-size=1280,900")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument("--lang=ru-RU")
    proxy = proxy_to_url(proxy or "")
    if proxy:
        opts.add_argument(f"--proxy-server={proxy}")
    opts.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36"
    )
    return opts


def _inject_cookies(driver, jwt_token: str, extra_cookies: Optional[Dict[str, str]] = None):
    driver.get("https://playerok.com")
    time.sleep(1.0)

    cookies: Dict[str, str] = {}
    if extra_cookies:
        cookies.update({k: v for k, v in extra_cookies.items() if v})
    if jwt_token:
        cookies["token"] = jwt_token

    for name, value in cookies.items():
        try:
            driver.add_cookie({
                "name": name,
                "value": value,
                "domain": ".playerok.com",
                "path": "/",
            })
        except Exception:
            try:
                driver.add_cookie({"name": name, "value": value})
            except Exception:
                pass
    driver.refresh()
    time.sleep(1.5)


def _page_is_404(driver) -> bool:
    try:
        src = (driver.page_source or "").lower()
        title = (driver.title or "").lower()
    except Exception:
        return False
    markers = (
        "страница не найдена",
        "page not found",
        "404",
        "вернуться на главную",
    )
    return any(m in src or m in title for m in markers)


def _page_blocked(driver) -> Optional[str]:
    from selenium.webdriver.common.by import By

    try:
        src = (driver.page_source or "").lower()
    except Exception:
        return None
    if "just a moment" in src or "cf-browser-verification" in src:
        return "Cloudflare блокирует headless-браузер — обновите JWT с того же IP"
    if "войти" in src and "token" not in src and "viewer" not in src:
        if driver.find_elements(By.XPATH, "//a[contains(., 'Войти')] | //button[contains(., 'Войти')]"):
            return "не авторизован в браузере (проверьте JWT)"
    return None


def _save_debug_screenshot(driver, slug: str) -> str:
    folder = os.path.join(os.path.dirname(__file__), "browser_debug")
    os.makedirs(folder, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in slug)[:40]
    path = os.path.join(folder, f"relist_{safe}_{int(time.time())}.png")
    try:
        driver.save_screenshot(path)
        return path
    except Exception:
        return ""


def _find_clickable(driver, xpaths, timeout: int, css_selectors=None):
    from selenium.webdriver.common.by import By

    deadline = time.time() + timeout
    while time.time() < deadline:
        for sel in css_selectors or []:
            try:
                el = driver.find_element(By.CSS_SELECTOR, sel)
                if el.is_displayed() and el.is_enabled():
                    return el
            except Exception:
                continue
        for xp in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xp):
                    if el.is_displayed() and el.is_enabled():
                        return el
            except Exception:
                continue
        time.sleep(0.4)
    return None


def _wait_enabled_confirm(driver, timeout: int):
    from selenium.webdriver.common.by import By

    xpaths = [
        "//div[@id='next-modal']//button[contains(., 'Подтвердить выставление')]",
        "//div[contains(@class,'MuiModal-root')]//button[contains(., 'Подтвердить выставление')]",
        "//div[contains(@class,'MuiModal-root')]//button[contains(., 'Подтвердить')]",
        "//div[contains(@class,'MuiModal-root')]//button[contains(., 'Выставить')]",
        "//div[contains(@class,'MuiModal-root')]//div[contains(@class,'MuiBox-root')]//button",
        "//body/div[contains(@class,'MuiModal-root')]//button[contains(@class,'MuiButton')]",
    ]
    deadline = time.time() + timeout
    while time.time() < deadline:
        for xp in xpaths:
            try:
                for el in driver.find_elements(By.XPATH, xp):
                    if not el.is_displayed():
                        continue
                    text = (el.text or "").strip().lower()
                    if text and "отмен" in text:
                        continue
                    disabled = el.get_attribute("disabled")
                    aria = el.get_attribute("aria-disabled")
                    if disabled in (None, False, "false") and aria not in ("true", True):
                        if el.is_enabled():
                            return el
            except Exception:
                continue
        time.sleep(0.5)
    return None


def _click_relist_flow(driver, priority_mode: str, timeout: int) -> Tuple[bool, str]:
    _find_clickable(driver, ["//div[@id='next-modal']"], 5)

    relist_css = []
    relist_xpaths = [
        "//div[@id='next-modal']//button[normalize-space(.)='Выставить повторно']",
        "//div[@id='next-modal']//button[contains(normalize-space(.), 'Выставить повторно')]",
        "//button[normalize-space(.)='Выставить повторно']",
        "//button[contains(normalize-space(.), 'Выставить повторно')]",
        "//a[contains(normalize-space(.), 'Выставить повторно')]",
        "//*[self::button or self::a or self::div[@role='button']]"
        "[contains(normalize-space(.), 'Выставить повторно')]",
        "//*[contains(@class,'MuiButton') and contains(., 'Выставить повторно')]",
    ]
    relist_btn = _find_clickable(
        driver, relist_xpaths, min(timeout, 45), css_selectors=relist_css,
    )
    if not relist_btn:
        return False, "кнопка «Выставить повторно» не найдена (#next-modal)"

    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", relist_btn)
    time.sleep(0.3)
    driver.execute_script("arguments[0].click();", relist_btn)
    time.sleep(1.5)

    modal_scope = "//div[contains(@class,'MuiModal-root') and not(@id='next-modal')]"
    if priority_mode in ("promotion", "promo"):
        tier_xpaths = [
            f"{modal_scope}//label[.//p[contains(., 'Премиум')]]",
            f"{modal_scope}//label[contains(., 'Премиум')]",
            f"{modal_scope}//label[1]",
            "//div[contains(@class,'MuiModal-root')]//label[1]",
        ]
    else:
        tier_xpaths = [
            f"{modal_scope}//label[.//p[contains(., 'Обычн')]]",
            f"{modal_scope}//label[contains(., 'Обычн')]",
            f"{modal_scope}//label[contains(., 'Бесплат')]",
            f"{modal_scope}//label[contains(., 'бесплат')]",
            f"{modal_scope}//label[2]",
            "//div[contains(@class,'MuiModal-root')]//label[2]",
        ]
    tier = _find_clickable(driver, tier_xpaths, 20)
    if tier:
        driver.execute_script("arguments[0].click();", tier)
        time.sleep(1.2)

    confirm_btn = _wait_enabled_confirm(driver, 30)
    if not confirm_btn:
        return False, "кнопка «Подтвердить выставление» не активировалась"

    driver.execute_script("arguments[0].scrollIntoView({block:'center'});", confirm_btn)
    time.sleep(0.2)
    driver.execute_script("arguments[0].click();", confirm_btn)
    time.sleep(3)
    return True, "перевыставлено через браузер"


def _build_relist_urls(
    *,
    deal_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    slug: str = "",
    username: str = "",
    item_id: str = "",
) -> list:
    urls = []
    if chat_id:
        cid = chat_id.strip()
        urls.append(f"https://playerok.com/chats/{cid}")
    if deal_id:
        did = deal_id.strip()
        urls.extend([
            f"https://playerok.com/deal/{did}",
            f"https://playerok.com/deals/{did}",
        ])
    if username:
        uname = username.strip().lstrip("@")
        urls.append(f"https://playerok.com/profile/{uname}/products")
    urls.append("https://playerok.com/products-sales")
    if slug:
        s = slug.strip("/")
        urls.append(f"https://playerok.com/products/{s}")
        if "-" in s:
            prefix = s.split("-", 1)[0]
            if prefix and prefix != s:
                urls.append(f"https://playerok.com/products/{prefix}")
    if item_id:
        iid = item_id.strip()
        urls.append(f"https://playerok.com/profile/products/{iid}")
    return urls


def browser_relist_item(
    jwt_token: str,
    item_slug: str,
    priority_mode: str = "free",
    *,
    deal_id: Optional[str] = None,
    chat_id: Optional[str] = None,
    username: str = "",
    item_id: str = "",
    proxy: str = "",
    headless: bool = True,
    timeout: int = 60,
    extra_cookies: Optional[Dict[str, str]] = None,
) -> Tuple[bool, str]:
    """
    Чат/сделка (#next-modal) или страница товара:
    «Выставить повторно» → «Обычный»/«Премиум» → «Подтвердить выставление».
    """
    if not jwt_token:
        return False, "нет JWT токена"
    if not item_slug and not deal_id and not chat_id:
        return False, "нет slug, deal_id или chat_id"

    try:
        from selenium import webdriver  # noqa: F401
    except ImportError:
        return False, "pip install selenium webdriver-manager"

    slug = (item_slug or "").strip("/")
    debug_tag = deal_id or chat_id or slug or "item"
    urls = _build_relist_urls(
        deal_id=deal_id,
        chat_id=chat_id,
        slug=slug,
        username=username,
        item_id=item_id,
    )

    driver = None
    last_err = "не удалось открыть страницу сделки/товара"
    tried = []
    try:
        driver = _create_driver(_build_chrome_options(headless=headless, proxy=proxy))
        driver.set_page_load_timeout(max(timeout, 30))
        _inject_cookies(driver, jwt_token, extra_cookies)

        for url in urls:
            tried.append(url.replace("https://playerok.com", ""))
            driver.get(url)
            time.sleep(2.5)

            if _page_is_404(driver):
                last_err = f"404 на {url}"
                continue

            blocked = _page_blocked(driver)
            if blocked:
                last_err = blocked
                continue

            ok, msg = _click_relist_flow(driver, priority_mode, timeout)
            if ok:
                return True, msg
            last_err = msg

        shot = _save_debug_screenshot(driver, debug_tag)
        hint = f" (пробовали: {', '.join(tried[:4])})"
        if not proxy:
            hint += " — укажите playerok_proxy в настройках, если без VPN сайт не открывается"
        if shot:
            last_err = f"{last_err}{hint} (скрин: {shot})"
        else:
            last_err = f"{last_err}{hint}"
        return False, last_err
    except Exception as e:
        if driver:
            shot = _save_debug_screenshot(driver, debug_tag)
            if shot:
                return False, f"браузер: {e} (скрин: {shot})"
        return False, f"браузер: {e}"
    finally:
        if driver:
            try:
                driver.quit()
            except Exception:
                pass
