#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Web-панель управления ботом."""

import json
import re
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any, List, Optional
from urllib.parse import parse_qs, unquote, urlparse

from config_manager import ConfigManager, parse_boost_manual_text
from env_config import EnvConfig
from order_database import OrderDatabase
from auth_utils import is_cookies_valid, is_token_valid, resolve_playerok_credentials
from config_manager import ConfigManager, parse_boost_manual_text
from env_config import EnvConfig
from order_database import OrderDatabase
from proxy_utils import (
    check_proxy_working,
    format_proxy_hint,
    is_proxy_valid,
    normalize_proxy_input,
)


class _DashboardState:
    user_db = None
    registry = None
    started_at = datetime.utcnow()


def _json_response(handler, code: int, data: Any):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(code)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _get_manager(uid: int):
    reg = _DashboardState.registry
    if not reg:
        return None
    try:
        return reg.get_manager(uid)
    except Exception:
        return None


def _is_admin(uid: int) -> bool:
    return EnvConfig.is_super_admin(uid)


def _get_admin_ids() -> List[int]:
    return list(EnvConfig.admin_ids or [])


def _save_admin_ids(admin_ids: List[int]):
    admin_ids = sorted(set(int(x) for x in admin_ids))
    EnvConfig.admin_ids = admin_ids
    try:
        cm = ConfigManager("config.json")
        cm.set("telegram", "admin_ids", value=admin_ids)
    except Exception:
        pass


def _check_admin_auth(handler) -> bool:
    """Доступ администратора: localhost или WEB_PANEL_TOKEN."""
    token = EnvConfig.web_panel_token
    client = handler.client_address[0] if handler.client_address else ""
    if client in ("127.0.0.1", "::1", "localhost") and not token:
        return True
    if not token:
        return client in ("127.0.0.1", "::1")
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer ") and auth[7:].strip() == token:
        return True
    if handler.headers.get("X-Panel-Token", "") == token:
        return True
    qs = parse_qs(urlparse(handler.path).query)
    if (qs.get("token") or [""])[0] == token:
        return True
    return False


def _check_auth(handler) -> bool:
    return _check_admin_auth(handler)


def _bearer_token(handler) -> str:
    auth = handler.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:].strip()
    return ""


def _get_user_auth(handler) -> Optional[int]:
    """Авторизация обычного пользователя: X-User-Id + web_token."""
    qs = parse_qs(urlparse(handler.path).query)
    uid_raw = handler.headers.get("X-User-Id") or (qs.get("uid") or [""])[0]
    token = (
        _bearer_token(handler)
        or handler.headers.get("X-User-Token", "")
        or (qs.get("utoken") or [""])[0]
    )
    if not uid_raw or not token:
        return None
    try:
        uid = int(uid_raw)
    except (TypeError, ValueError):
        return None
    db = _DashboardState.user_db
    if not db or not db.verify_web_token(uid, token):
        return None
    user = db.get_user(uid)
    if not user or user.get("is_banned"):
        return None
    if not db.is_subscription_active(uid) and not EnvConfig.is_super_admin(uid):
        return None
    return uid


def _auth_required_admin(handler) -> bool:
    if _check_admin_auth(handler):
        return False
    _json_response(handler, 401, {"error": "Unauthorized — укажите WEB_PANEL_TOKEN"})
    return True


def _auth_required_user(handler) -> Optional[int]:
    uid = _get_user_auth(handler)
    if uid:
        return uid
    _json_response(handler, 401, {"error": "Unauthorized — войдите как пользователь"})
    return None


def _auth_required(handler) -> bool:
    return _auth_required_admin(handler)


def _global_analytics() -> dict:
    db = _DashboardState.user_db
    users = db.list_users(500) if db else []
    totals = {
        "users": len(users),
        "active_subscriptions": 0,
        "running_bots": 0,
        "orders_total": 0,
        "completed_total": 0,
        "boost_completed": 0,
        "income_all": 0.0,
        "income_today": 0.0,
        "income_week": 0.0,
        "income_month": 0.0,
        "profit_all": 0.0,
        "profit_today": 0.0,
        "profit_week": 0.0,
        "profit_month": 0.0,
        "reviews_total": 0,
        "reviews_5star": 0,
        "daily": {},
    }
    for u in users:
        uid = u["telegram_id"]
        if db.is_subscription_active(uid):
            totals["active_subscriptions"] += 1
        mgr = _get_manager(uid)
        if mgr and mgr.is_running():
            totals["running_bots"] += 1
        if not mgr:
            continue
        st = OrderDatabase(mgr._orders_db).get_income_stats()
        stats = OrderDatabase(mgr._orders_db).get_stats()
        totals["orders_total"] += stats.get("total", 0)
        totals["completed_total"] += st.get("completed_total", 0)
        totals["boost_completed"] += st.get("boost_completed", 0)
        totals["income_all"] += st.get("income_all", 0)
        totals["income_today"] += st.get("income_today", 0)
        totals["income_week"] += st.get("income_week", 0)
        totals["income_month"] += st.get("income_month", 0)
        totals["profit_all"] += st.get("profit_all", 0)
        totals["profit_today"] += st.get("profit_today", 0)
        totals["profit_week"] += st.get("profit_week", 0)
        totals["profit_month"] += st.get("profit_month", 0)
        totals["reviews_total"] += st.get("reviews_total", 0)
        totals["reviews_5star"] += st.get("reviews_5star", 0)
        for day in st.get("daily", []):
            d = day["date"]
            if d not in totals["daily"]:
                totals["daily"][d] = {"date": d, "orders": 0, "income": 0.0}
            totals["daily"][d]["orders"] += day.get("orders", 0)
            totals["daily"][d]["income"] += day.get("income", 0)
    totals["daily"] = sorted(totals["daily"].values(), key=lambda x: x["date"])[-30:]
    for k in ("income_all", "income_today", "income_week", "income_month",
              "profit_all", "profit_today", "profit_week", "profit_month"):
        totals[k] = round(totals[k], 2)
    return totals


def _user_analytics(uid: int) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"error": "manager not found"}
    db = OrderDatabase(mgr._orders_db)
    return {**db.get_income_stats(), **db.get_stats()}


def _user_row(u: dict) -> dict:
    db = _DashboardState.user_db
    uid = u["telegram_id"]
    sub = db.is_subscription_active(uid) if db else False
    mgr = _get_manager(uid)
    running = mgr.is_running() if mgr else False
    stats = {}
    if mgr:
        stats = OrderDatabase(mgr._orders_db).get_stats()
    sub_until = u.get("subscription_until") or ""
    return {
        "telegram_id": uid,
        "username": u.get("username") or "",
        "first_name": u.get("first_name") or "",
        "subscription_active": sub,
        "subscription_until": sub_until,
        "is_admin": _is_admin(uid),
        "is_banned": bool(u.get("is_banned")),
        "bot_running": running,
        "stats": stats,
    }


def _user_detail(uid: int) -> dict:
    db = _DashboardState.user_db
    mgr = _get_manager(uid)
    if not db:
        return {"error": "no db"}
    u = db.get_user(uid)
    if not u:
        return {"error": "user not found"}
    row = _user_row(u)
    settings = {}
    status_text = ""
    if mgr:
        settings = dict(mgr.cm.get("settings", default={}) or {})
        restore = mgr.cm.get_auto_restore_items()
        settings["auto_restore_expired"] = restore.get("expired", False)
        settings["auto_restore_all"] = restore.get("all", True)
        settings["auto_restore_sold"] = restore.get("sold", True)
        bump = mgr.cm.get_auto_bump_items()
        settings["auto_bump_enabled"] = bump.get("enabled", False)
        complete = mgr.cm.get_auto_complete_deals()
        settings["auto_complete_deals"] = complete.get("enabled", False)
        status_text = mgr.get_status_text()
    return {**row, "settings": settings, "status_text": status_text}


def _list_orders(uid: int) -> list:
    mgr = _get_manager(uid)
    if not mgr:
        return []
    db = OrderDatabase(mgr._orders_db)
    return [
        {
            "playerok_order_id": o.get("playerok_order_id"),
            "seller_name": o.get("seller_name"),
            "service_name": o.get("service_name"),
            "price": o.get("price"),
            "status": o.get("status"),
            "order_type": o.get("order_type"),
            "vexboost_order_id": o.get("vexboost_order_id"),
            "item_id": o.get("item_id"),
            "created_at": o.get("created_at"),
            "review_rating": o.get("review_rating"),
            "is_combo": bool(o.get("is_combo")),
            "net_profit": o.get("net_profit"),
            "vexboost_cost": o.get("vexboost_cost"),
            "sale_commission": o.get("sale_commission"),
            "premium_fee": o.get("premium_fee"),
            "withdrawal_fee": o.get("withdrawal_fee"),
        }
        for o in db.get_all_orders(limit=100)
    ]


def _update_settings(uid: int, body: dict) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    allowed = {
        "auto_confirm_goods",
        "auto_restore_expired", "auto_restore_all", "auto_restore_sold",
        "auto_bump_enabled", "auto_complete_deals",
        "relist_ask_before", "enable_chat_viewing", "auto_confirm_links",
        "relist_priority", "check_interval", "status_check_interval",
        "auto_review_thanks", "refill_reminder_enabled", "refill_reminder_days",
        "refill_reminder_max",
    }
    settings = mgr.cm.get("settings", default={}) or {}
    for key, val in body.items():
        if key not in allowed:
            continue
        if key in ("check_interval", "status_check_interval", "refill_reminder_days",
                     "refill_reminder_max"):
            try:
                val = int(val)
            except (TypeError, ValueError):
                continue
        elif key in ("auto_confirm_goods",
                     "relist_ask_before", "enable_chat_viewing", "auto_confirm_links",
                     "auto_review_thanks", "refill_reminder_enabled",
                     "auto_restore_expired", "auto_restore_all", "auto_restore_sold",
                     "auto_bump_enabled", "auto_complete_deals"):
            val = bool(val)
        if key == "auto_restore_expired":
            restore = dict(mgr.cm.get_auto_restore_items())
            restore["expired"] = val
            settings["auto_restore_items"] = restore
            continue
        if key == "auto_restore_all":
            restore = dict(mgr.cm.get_auto_restore_items())
            restore["all"] = val
            settings["auto_restore_items"] = restore
            continue
        if key == "auto_restore_sold":
            restore = dict(mgr.cm.get_auto_restore_items())
            restore["sold"] = val
            settings["auto_restore_items"] = restore
            continue
        if key == "auto_bump_enabled":
            bump = dict(mgr.cm.get_auto_bump_items())
            bump["enabled"] = val
            settings["auto_bump_items"] = bump
            continue
        if key == "auto_complete_deals":
            complete = dict(mgr.cm.get_auto_complete_deals())
            complete["enabled"] = val
            settings["auto_complete_deals"] = complete
            continue
        settings[key] = val
    mgr.cm.set("settings", value=settings)
    mgr.reload_config()
    return {"ok": True, "settings": settings}


def _list_boost(uid: int) -> list:
    mgr = _get_manager(uid)
    if not mgr:
        return []
    result = []
    for e in mgr.cm.iter_boost_products():
        item = {
            "config_key": e["config_key"],
            "label": e["label"],
            "keyword": e["keyword"],
            "service_id": e["service_id"],
            "quantity": e["quantity"],
            "combo": bool(e.get("combo")),
        }
        if e.get("combo"):
            item["services"] = e.get("services", [])
            item["combo_summary"] = e.get("combo_summary", "")
        item["refill_available"] = bool(e.get("refill_available", True))
        result.append(item)
    return result


def _add_boost_from_entry(uid: int, entry: dict) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    if entry.get("combo"):
        ok, result = mgr.cm.add_boost_combo(
            entry["label"],
            entry["keyword"],
            entry["services"],
            refill_available=bool(entry.get("refill_available", True)),
        )
        if ok:
            mgr.reload_config()
            return {"ok": True, "config_key": result, "message": "Комбо добавлено"}
        return {"ok": False, "error": result}
    ok, result = mgr.cm.add_boost_product(
        entry["label"],
        entry["keyword"],
        entry["service_id"],
        entry["quantity"],
        refill_available=bool(entry.get("refill_available", True)),
    )
    if ok:
        mgr.reload_config()
        return {"ok": True, "config_key": result, "message": "Услуга добавлена"}
    return {"ok": False, "error": result}


def _add_boost(uid: int, body: dict) -> dict:
    if body.get("text"):
        entry, err = parse_boost_manual_text(body.get("text", ""))
        if err:
            return {"ok": False, "error": err}
        return _add_boost_from_entry(uid, entry)
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    label = (body.get("label") or "").strip()
    keyword = (body.get("keyword") or "").strip()
    if body.get("combo") or body.get("services"):
        services = body.get("services") or []
        if not label or not keyword or len(services) < 2:
            return {"ok": False, "error": "Комбо: название, фраза и минимум 2 услуги"}
        ok, result = mgr.cm.add_boost_combo(
            label, keyword, services,
            refill_available=bool(body.get("refill_available", True)),
        )
        if ok:
            mgr.reload_config()
            return {"ok": True, "config_key": result, "message": "Комбо добавлено"}
        return {"ok": False, "error": result}
    try:
        service_id = int(body.get("service_id", 0))
        quantity = int(body.get("quantity", 1))
    except (TypeError, ValueError):
        return {"ok": False, "error": "service_id и quantity должны быть числами"}
    if not label or not keyword or not service_id:
        return {"ok": False, "error": "Заполните название, фразу и Vex ID"}
    ok, result = mgr.cm.add_boost_product(
        label, keyword, service_id, quantity,
        refill_available=bool(body.get("refill_available", True)),
    )
    if ok:
        mgr.reload_config()
        return {"ok": True, "config_key": result, "message": "Услуга добавлена"}
    return {"ok": False, "error": result}


def _remove_boost(uid: int, config_key: str) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    ok, msg = mgr.cm.remove_boost_product(config_key)
    if ok:
        mgr.reload_config()
        return {"ok": True, "message": msg}
    return {"ok": False, "error": msg}


def _update_boost(uid: int, config_key: str, body: dict) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    ok, result = mgr.cm.update_boost_product(config_key, body)
    if ok:
        mgr.reload_config()
        return {"ok": True, "config_key": result, "message": "Услуга обновлена"}
    return {"ok": False, "error": result}


def _order_action(uid: int, order_id: str, action: str) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    actions = {
        "confirm": lambda: _confirm_order(mgr, order_id),
        "relist": lambda: mgr.execute_relist(order_id, "free"),
        "relist_promo": lambda: mgr.execute_relist(order_id, "promotion"),
        "cancel": lambda: mgr.admin_cancel_order(order_id),
        "delete": lambda: mgr.admin_delete_order(order_id),
        "refill": lambda: mgr.admin_refill_order(order_id),
    }
    fn = actions.get(action)
    if not fn:
        return {"ok": False, "error": f"unknown action: {action}"}
    ok, msg = fn()
    return {"ok": ok, "message": msg}


def _user_order_action(uid: int, order_id: str, action: str) -> dict:
    """Действия с заказом для обычного пользователя (без refill)."""
    if action == "refill":
        return {"ok": False, "error": "Refill доступен только администратору"}
    return _order_action(uid, order_id, action)


def _update_credentials(uid: int, body: dict) -> dict:
    mgr = _get_manager(uid)
    db = _DashboardState.user_db
    if not mgr or not db:
        return {"ok": False, "error": "manager not found"}
    cfg = mgr.cm.config
    if "jwt" in body:
        jwt = (body.get("jwt") or "").strip()
        if jwt and not is_token_valid(jwt):
            return {"ok": False, "error": "JWT должен быть валидным токеном (eyJ...)"}
        cfg["playerok_jwt_token"] = jwt
    if "cookies" in body:
        cookies = (body.get("cookies") or "").strip()
        if cookies and not is_cookies_valid(cookies):
            return {"ok": False, "error": "Неверный формат cookies (нужен Header String с token=...)"}
        cfg["playerok_cookies"] = cookies
    if "vexboost_key" in body or "vexboost_url" in body:
        vex = cfg.get("vexboost") or {}
        raw_key = (body.get("vexboost_key") or "").strip()
        if "vexboost_key" in body:
            if "|" in raw_key:
                key_part, url_part = raw_key.split("|", 1)
                vex["api_key"] = key_part.strip()
                vex["api_url"] = url_part.strip() or vex.get("api_url")
            else:
                vex["api_key"] = raw_key
        if "vexboost_url" in body:
            vex["api_url"] = (body.get("vexboost_url") or "").strip() or vex.get("api_url")
        cfg["vexboost"] = vex
    if "proxy" in body:
        proxy_raw = (body.get("proxy") or "").strip()
        settings = cfg.get("settings") or {}
        if proxy_raw in ("", "-", "нет", "none"):
            mgr.cm.set_playerok_proxies([])
        else:
            lines = [ln.strip() for ln in proxy_raw.replace(",", "\n").splitlines() if ln.strip()]
            cleaned = []
            for line in lines:
                proxy_val = normalize_proxy_input(line)
                if not is_proxy_valid(proxy_val):
                    return {
                        "ok": False,
                        "error": f"Неверный формат прокси: {line[:60]}. Формат: {format_proxy_hint()}",
                    }
                cleaned.append(proxy_val)
            if not cleaned:
                return {"ok": False, "error": "Укажите хотя бы один прокси"}
            mgr.cm.set_playerok_proxies(cleaned)
            working = []
            failed = []
            for proxy_val in cleaned:
                ok, _ = check_proxy_working(proxy_val)
                if ok:
                    working.append(proxy_val)
                else:
                    failed.append(proxy_val)
            cfg["settings"] = mgr.cm.get("settings", default={}) or {}
            db.save_config(uid, cfg)
            mgr.reload_config()
            if failed:
                return {
                    "ok": True,
                    "message": f"Proxies saved: {len(cleaned)}. Probe did not confirm {len(failed)}, but the bot will still try them during PlayerOK login.",
                    "failed_proxies": failed,
                    "working_proxies": working,
                }
            return {"ok": True, "message": f"Proxies saved and checked: {len(working)}"}
            if not working and failed:
                if body.get("force_proxy"):
                    mgr.cm.set_playerok_proxies(failed)
                else:
                    return {
                        "ok": False,
                        "error": "Прокси не прошли проверку. Добавьте force_proxy=true чтобы сохранить без проверки.",
                        "failed_proxies": failed,
                    }
            elif failed:
                if body.get("force_proxy"):
                    mgr.cm.set_playerok_proxies(working + failed)
                else:
                    return {
                        "ok": False,
                        "error": (
                            f"Часть прокси не прошла проверку ({len(failed)} из {len(cleaned)}). "
                            "force_proxy=true чтобы сохранить все."
                        ),
                        "failed_proxies": failed,
                        "working_proxies": working,
                    }
            else:
                mgr.cm.set_playerok_proxies(working)
        cfg["settings"] = mgr.cm.get("settings", default={}) or {}
    db.save_config(uid, cfg)
    mgr.reload_config()
    return {"ok": True, "message": "Сохранено"}


def _get_messages(uid: int) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {}
    msgs = mgr.cm.get("messages", default={}) or {}
    result = {}
    for key in ("welcome", "accepted", "completed"):
        entry = msgs.get(key) or {}
        result[key] = {
            "mode": entry.get("mode", "preset"),
            "preset": entry.get("preset", 1),
            "custom": entry.get("custom", ""),
        }
    return result


def _update_message(uid: int, msg_type: str, body: dict) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    if msg_type not in ("welcome", "accepted", "completed"):
        return {"ok": False, "error": "unknown message type"}
    if body.get("mode") == "preset":
        mgr.cm.set("messages", msg_type, value={
            "mode": "preset",
            "preset": int(body.get("preset", 1)),
            "custom": "",
        })
    else:
        mgr.cm.set("messages", msg_type, value={
            "mode": "custom",
            "preset": 1,
            "custom": (body.get("custom") or "").strip(),
        })
    mgr.reload_config()
    return {"ok": True, "message": "Сохранено"}


def _get_balance(uid: int) -> dict:
    mgr = _get_manager(uid)
    if not mgr:
        return {"ok": False, "error": "manager not found"}
    ok, msg = mgr.get_vexboost_balance()
    return {"ok": ok, "message": msg}


def _user_referral_info(uid: int) -> dict:
    db = _DashboardState.user_db
    if not db:
        return {}
    from subscription import REFERRAL_BONUS_DAYS
    rs = db.get_referral_stats(uid)
    return {
        "bonus_days": REFERRAL_BONUS_DAYS,
        "count": rs.get("count", 0),
        "earned_days": rs.get("bonus_days", 0),
        "channel": EnvConfig.news_channel,
    }


def _confirm_order(mgr, order_id: str):
    ok, msg = mgr.admin_complete_order(order_id)
    parser = None
    try:
        from playerok_parser import PlayerokParser
        proxies = mgr.cm.get_playerok_connect_proxies()
        for proxy in proxies:
            candidate = PlayerokParser(
                cookies_dict=resolve_playerok_credentials(mgr.cm.config),
                proxy=proxy,
            )
            if candidate.login_to_playerok():
                parser = candidate
                break
            candidate.close()
        if parser:
            parser.confirm_order(order_id)
    except Exception as e:
        msg = f"{msg}; API: {e}"
    finally:
        if parser:
            parser.close()
    return ok, msg


_LOGIN_HTML = r"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PLRK — Вход</title>
<style>
:root{--bg:#090b10;--surface:#12151c;--surface2:#1a1f2b;--border:#2e3548;--text:#eef0f4;--muted:#8b95a8;--accent:#5b9cf5;--accent2:#7c6cf0;--green:#3dd68c}
*{box-sizing:border-box;margin:0;padding:0}
body{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:var(--bg);color:var(--text);font-family:Inter,system-ui,sans-serif;padding:20px}
.box{background:var(--surface);border:1px solid var(--border);border-radius:20px;padding:32px;width:min(440px,100%);box-shadow:0 12px 48px rgba(0,0,0,.5)}
h1{font-size:1.35rem;margin:0 0 6px;background:linear-gradient(135deg,var(--accent),var(--accent2));-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.sub{color:var(--muted);font-size:.88rem;margin:0 0 22px;line-height:1.5}
.tabs{display:flex;gap:8px;margin-bottom:20px;background:var(--surface2);padding:5px;border-radius:12px}
.tab{flex:1;padding:10px;border:none;border-radius:9px;background:transparent;color:var(--muted);cursor:pointer;font-weight:600;font-size:.85rem;transition:.15s}
.tab.active{background:linear-gradient(135deg,var(--accent),#4a7fd4);color:#fff}
.panel{display:none}.panel.active{display:block}
label{display:block;font-size:.78rem;color:var(--muted);margin:12px 0 6px;text-transform:uppercase;letter-spacing:.04em}
input{width:100%;padding:13px 15px;border-radius:12px;border:1px solid var(--border);background:var(--surface2);color:var(--text);font-size:.92rem;outline:none;transition:.15s}
input:focus{border-color:var(--accent);box-shadow:0 0 0 3px rgba(91,156,245,.15)}
.hint{font-size:.78rem;color:var(--muted);margin-top:10px;line-height:1.55;padding:12px;background:var(--surface2);border-radius:10px;border-left:3px solid var(--accent)}
button.btn{margin-top:18px;width:100%;padding:13px;border:none;border-radius:12px;background:linear-gradient(135deg,var(--accent),#4a7fd4);color:#fff;font-weight:700;cursor:pointer;font-size:.95rem;transition:.15s}
button.btn:hover{filter:brightness(1.08)}
.err{color:#f56565;font-size:.82rem;margin-top:10px;display:none}
</style></head><body>
<div class="box">
<h1>PLRK Bot</h1>
<p class="sub">Войдите через Telegram ID и токен из бота</p>
<label>Telegram ID</label>
<input id="userId" type="number" placeholder="123456789">
<label>Токен входа</label>
<input id="userToken" type="password" placeholder="Из бота → 🌐 Веб-панель">
<div class="hint">ID и токен можно получить в Telegram-боте: главное меню → <b>🌐 Веб-панель</b></div>
<button class="btn" onclick="loginUser()">Войти</button>
<div class="err" id="errBox"></div>
</div>
<script>
function showErr(msg){const e=document.getElementById('errBox');e.textContent=msg;e.style.display='block'}
async function loginUser(){
  const uid=document.getElementById('userId').value.trim();
  const token=document.getElementById('userToken').value.trim();
  if(!uid||!token)return showErr('Введите ID и токен');
  const r=await fetch('/api/auth/user',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({uid:+uid,token})});
  const d=await r.json();
  if(!d.ok)return showErr(d.error||'Ошибка входа');
  localStorage.setItem('plrk_uid',uid);localStorage.setItem('plrk_utoken',token);
  localStorage.removeItem('plrk_token');location.href='/app';
}
if(localStorage.getItem('plrk_utoken')&&localStorage.getItem('plrk_uid'))location.href='/app';
else if(localStorage.getItem('plrk_token'))location.href='/?token='+encodeURIComponent(localStorage.getItem('plrk_token'));
</script></body></html>"""

_DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PLRK Bot — Панель</title>
<style>
:root{--bg:#090b10;--surface:#12151c;--surface2:#1a1f2b;--surface3:#222838;--border:#2e3548;--text:#eef0f4;--muted:#8b95a8;--accent:#5b9cf5;--accent2:#7c6cf0;--green:#3dd68c;--red:#f56565;--yellow:#f6c343;--purple:#b794f6;--radius:12px;--shadow:0 4px 24px rgba(0,0,0,.35)}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,'Segoe UI',system-ui,sans-serif;background:var(--bg);color:var(--text);min-height:100vh;display:flex}
aside{width:280px;background:var(--surface);border-right:1px solid var(--border);display:flex;flex-direction:column;flex-shrink:0}
.logo{padding:20px 18px 12px;font-size:1.1rem;font-weight:700;background:linear-gradient(135deg,var(--accent),var(--accent2));-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.tabs{display:flex;padding:0 12px 8px;gap:6px}
.tab{flex:1;padding:8px;border:none;border-radius:8px;background:var(--surface2);color:var(--muted);cursor:pointer;font-size:.78rem;font-weight:600;transition:.15s}
.tab.active{background:var(--accent);color:#fff}
.search-wrap{padding:8px 12px}
.search{width:100%;padding:10px 14px;border-radius:var(--radius);border:1px solid var(--border);background:var(--surface2);color:var(--text);font-size:.85rem;outline:none}
.search:focus{border-color:var(--accent)}
.user-list{flex:1;overflow-y:auto;padding:4px 10px 12px}
.user-item{padding:11px 13px;border-radius:var(--radius);cursor:pointer;margin-bottom:5px;border:1px solid transparent;transition:.15s}
.user-item:hover{background:var(--surface2)}
.user-item.active{background:var(--surface3);border-color:var(--accent)}
.user-item .top{display:flex;align-items:center;gap:6px}
.user-item .name{font-weight:600;font-size:.88rem;flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.user-item .meta{font-size:.72rem;color:var(--muted);margin-top:3px}
.chip{font-size:.65rem;padding:2px 6px;border-radius:4px;font-weight:700}
.chip-admin{background:#2a2040;color:#b794f6}
.chip-sub{background:#1a3028;color:var(--green)}
.chip-ban{background:#301818;color:var(--red)}
main{flex:1;overflow-y:auto;padding:28px 32px}
.header{display:flex;align-items:flex-start;justify-content:space-between;margin-bottom:28px;flex-wrap:wrap;gap:16px}
.header h2{font-size:1.5rem;font-weight:700}
.header .uid{color:var(--muted);font-size:.85rem;font-weight:400}
.btn{padding:9px 18px;border-radius:var(--radius);border:none;cursor:pointer;font-size:.84rem;font-weight:600;transition:.15s;display:inline-flex;align-items:center;gap:6px}
.btn-primary{background:linear-gradient(135deg,var(--accent),#4a7fd4);color:#fff}
.btn-danger{background:var(--red);color:#fff}
.btn-success{background:var(--green);color:#0b0d12}
.btn-sm{padding:6px 10px;font-size:.75rem;border-radius:8px}
.btn-icon{width:32px;height:32px;padding:0;justify-content:center;border-radius:8px;background:var(--surface2);border:1px solid var(--border);color:var(--text);position:relative}
.btn-icon:hover{border-color:var(--accent);background:var(--surface3)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:14px;margin-bottom:28px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:18px;box-shadow:var(--shadow)}
.card .label{font-size:.78rem;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.card .value{font-size:1.5rem;font-weight:700;margin-top:6px;color:var(--accent)}
.card .value.gold{color:var(--yellow)}.card .value.green{color:var(--green)}.card .value.purple{color:var(--purple)}.card .value.sm{font-size:.95rem;color:var(--text)}
.bar-chart{display:flex;align-items:flex-end;gap:6px;height:120px;margin-top:12px}
.bar{flex:1;background:linear-gradient(180deg,var(--accent),var(--accent2));border-radius:6px 6px 0 0;min-height:4px;position:relative}
.bar span{position:absolute;bottom:-18px;left:50%;transform:translateX(-50%);font-size:.6rem;color:var(--muted);white-space:nowrap}
.combo-tag{font-size:.65rem;background:#2a2040;color:var(--purple);padding:2px 6px;border-radius:4px;margin-left:4px}
.section{margin-bottom:28px}
.section-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.section h3{font-size:.82rem;color:var(--muted);text-transform:uppercase;letter-spacing:.06em;font-weight:700}
table{width:100%;border-collapse:collapse;background:var(--surface);border-radius:var(--radius);overflow:hidden;border:1px solid var(--border)}
th,td{padding:11px 14px;text-align:left;border-bottom:1px solid var(--border);font-size:.84rem}
th{color:var(--muted);font-weight:600;background:var(--surface2);font-size:.75rem;text-transform:uppercase}
.badge{display:inline-block;padding:3px 9px;border-radius:6px;font-size:.7rem;font-weight:700}
.b-green{background:#1a3a28;color:var(--green)}.b-red{background:#3a1a1a;color:var(--red)}
.b-yellow{background:#3a3018;color:var(--yellow)}.b-blue{background:#1a2840;color:var(--accent)}
.actions{display:flex;gap:5px;flex-wrap:wrap}
.toggle-row{display:flex;align-items:center;justify-content:space-between;padding:12px 0;border-bottom:1px solid var(--border)}
.toggle-row:last-child{border:none}
.switch{position:relative;width:44px;height:24px;flex-shrink:0}
.switch input{opacity:0;width:0;height:0}
.slider{position:absolute;cursor:pointer;inset:0;background:var(--border);border-radius:24px;transition:.2s}
.slider:before{content:'';position:absolute;height:18px;width:18px;left:3px;bottom:3px;background:#fff;border-radius:50%;transition:.2s}
.switch input:checked+.slider{background:var(--accent)}
.switch input:checked+.slider:before{transform:translateX(20px)}
.toast{position:fixed;bottom:24px;right:24px;padding:14px 22px;border-radius:var(--radius);background:var(--surface2);border:1px solid var(--border);z-index:999;box-shadow:var(--shadow);max-width:400px;font-size:.88rem}
.empty{color:var(--muted);padding:48px;text-align:center;font-size:.9rem}
.status-pre{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:16px;font-size:.8rem;white-space:pre-wrap;line-height:1.55;max-height:260px;overflow-y:auto;color:var(--muted)}
select,input[type=number],input[type=text]{background:var(--surface2);color:var(--text);border:1px solid var(--border);border-radius:8px;padding:8px 12px;font-size:.85rem}
.form-row{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-top:12px}
.form-row input{flex:1;min-width:120px}
.boost-form label{display:block;font-size:.72rem;color:var(--muted);margin:10px 0 4px;text-transform:uppercase}
.boost-form input,.boost-form select{width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--surface2);color:var(--text);font-size:.85rem;margin-bottom:4px;outline:none}
.boost-form input:focus,.boost-form select:focus{border-color:var(--accent)}
.combo-svc-row{background:var(--surface2);border:1px solid var(--border);border-radius:10px;padding:10px;margin-bottom:8px}
.svc-row-head{font-size:.72rem;color:var(--purple);margin-bottom:6px;font-weight:600}
.admin-panel{padding:12px}
.admin-item{display:flex;align-items:center;justify-content:space-between;padding:10px 0;border-bottom:1px solid var(--border)}
[data-tip]{position:relative}
[data-tip]:hover::after{content:attr(data-tip);position:absolute;bottom:calc(100% + 6px);left:50%;transform:translateX(-50%);background:#1e2433;color:#fff;padding:6px 10px;border-radius:6px;font-size:.72rem;white-space:nowrap;z-index:50;border:1px solid var(--border);pointer-events:none}
@media(max-width:768px){body{flex-direction:column}aside{width:100%;max-height:240px}}
</style></head><body>
<aside>
  <div class="logo">PLRK Admin Panel</div>
  <div class="tabs">
    <button class="tab active" id="tabDash" onclick="setTab('dashboard')">📊 Дашборд</button>
    <button class="tab" id="tabUsers" onclick="setTab('users')">👥 Юзеры</button>
    <button class="tab" id="tabAdmins" onclick="setTab('admins')">🛡 ADM</button>
  </div>
  <div class="search-wrap"><input class="search" id="searchInput" placeholder="🔍 ID, @username, имя..." oninput="debounceSearch()"></div>
  <div class="user-list" id="userList"></div>
</aside>
<main id="mainContent"><div class="empty">Загрузка...</div></main>
<div id="toast" style="display:none" class="toast"></div>
<script>
let selectedUid=null,refreshTimer=null,currentTab='dashboard',searchTimer=null,allUsers=[];
const $=id=>document.getElementById(id);
const TIPS={confirm:'Подтвердить заказ на PlayerOK',relist:'Перевыставить бесплатно',relist_promo:'Перевыставить с продвижением',refill:'Дозаказ Vexboost',cancel:'Отменить заказ',delete:'Удалить из базы'};
const TOKEN=localStorage.getItem('plrk_token')||new URLSearchParams(location.search).get('token')||'';
function apiHeaders(){const h={'Content-Type':'application/json'};if(TOKEN)h['Authorization']='Bearer '+TOKEN;return h}
async function api(path,opts={}){const r=await fetch(path+(path.includes('?')?'&':'?')+'token='+encodeURIComponent(TOKEN),{...opts,headers:{...apiHeaders(),...(opts.headers||{})}});if(r.status===401){localStorage.removeItem('plrk_token');location.href='/';return{};}return r.json()}
function fmtMoney(n){return new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(n||0)+' ₽'}
function badge(st){const m={completed:'b-green',cancelled:'b-red',pending:'b-yellow',in_progress:'b-blue',goods:'b-blue'};return `<span class="badge ${m[st]||'b-yellow'}">${st||'?'}</span>`}
function toast(msg,ok=true){const t=$('toast');t.textContent=msg;t.style.borderColor=ok?'var(--green)':'var(--red)';t.style.display='block';setTimeout(()=>t.style.display='none',4000)}
function debounceSearch(){clearTimeout(searchTimer);searchTimer=setTimeout(loadUsers,300)}
function setTab(tab){currentTab=tab;['tabDash','tabUsers','tabAdmins'].forEach(id=>{const el=$(id);if(el)el.classList.toggle('active',(id==='tabDash'&&tab==='dashboard')||(id==='tabUsers'&&tab==='users')||(id==='tabAdmins'&&tab==='admins'))});if(tab==='dashboard'){renderDashboard();if(refreshTimer)clearInterval(refreshTimer);refreshTimer=setInterval(renderDashboard,30000);return}loadUsers();if(tab==='admins'&&!selectedUid)renderAdmins();else if(!selectedUid&&tab==='users')$('mainContent').innerHTML='<div class="empty">← Выберите пользователя</div>'}
async function renderDashboard(){const d=await api('/api/analytics');const mc=$('mainContent');const maxInc=Math.max(...(d.daily||[]).map(x=>x.income),1);
mc.innerHTML=`<div class="header"><div><h2>📊 Общая аналитика</h2><div class="uid">Доход и отзывы по всем аккаунтам</div></div>
<button class="btn btn-sm btn-icon" onclick="renderDashboard()" data-tip="Обновить">🔄</button></div>
<div class="grid">
<div class="card"><div class="label">Доход всего</div><div class="value gold">${fmtMoney(d.income_all)}</div></div>
<div class="card"><div class="label">Сегодня</div><div class="value green">${fmtMoney(d.income_today)}</div></div>
<div class="card"><div class="label">За 7 дней</div><div class="value">${fmtMoney(d.income_week)}</div></div>
<div class="card"><div class="label">За 30 дней</div><div class="value">${fmtMoney(d.income_month)}</div></div>
<div class="card"><div class="label">Чистая прибыль</div><div class="value green">${fmtMoney(d.profit_all)}</div></div>
<div class="card"><div class="label">Прибыль сегодня</div><div class="value green">${fmtMoney(d.profit_today)}</div></div>
<div class="card"><div class="label">Завершено</div><div class="value">${d.completed_total||0}</div></div>
<div class="card"><div class="label">Накрутка</div><div class="value purple">${d.boost_completed||0}</div></div>
<div class="card"><div class="label">Отзывы 5★</div><div class="value green">${d.reviews_5star||0}</div></div>
<div class="card"><div class="label">Боты онлайн</div><div class="value sm">${d.running_bots||0} / ${d.users||0}</div></div>
</div>
<div class="section"><h3>📈 Доход за 30 дней</h3><div class="card"><div class="bar-chart">${(d.daily||[]).map(day=>`<div class="bar" style="height:${Math.max(4,day.income/maxInc*100)}%" title="${day.date}: ${fmtMoney(day.income)}"><span>${day.date.slice(5)}</span></div>`).join('')||'<div class="empty">Нет данных</div>'}</div></div></div>`}
async function loadUsers(){const q=$('searchInput').value.trim();const url=q?`/api/users?q=${encodeURIComponent(q)}`:'/api/users';const d=await api(url);allUsers=d.users||[];const list=currentTab==='admins'?allUsers.filter(u=>u.is_admin):allUsers;const el=$('userList');
if(!list.length){el.innerHTML=`<div class="empty">${currentTab==='admins'?'Нет админов':'Никого не найдено'}</div>`;return}
el.innerHTML=list.map(u=>`<div class="user-item ${u.telegram_id===selectedUid?'active':''}" onclick="selectUser(${u.telegram_id})"><div class="top"><span class="name">${u.username?'@'+u.username:u.first_name||'ID '+u.telegram_id}</span>${u.is_admin?'<span class="chip chip-admin">ADM</span>':''}</div><div class="meta">${u.bot_running?'🟢':'⚫'} ${u.subscription_active?'<span class="chip chip-sub">SUB</span>':'нет подписки'} · ${u.stats?.total||0} заказов</div></div>`).join('')}
async function selectUser(uid){selectedUid=uid;currentTab='users';$('tabDash').classList.remove('active');$('tabUsers').classList.add('active');$('tabAdmins').classList.remove('active');await renderUser();if(refreshTimer)clearInterval(refreshTimer);refreshTimer=setInterval(()=>{if(selectedUid)renderUser(true)},20000)}
async function renderUser(silent=false){if(!selectedUid)return;if(currentTab==='admins'){renderAdmins();return}
const d=await api('/api/user/'+selectedUid);const an=await api('/api/user/'+selectedUid+'/analytics');if(d.error){if(!silent)$('mainContent').innerHTML=`<div class="empty">${d.error}</div>`;return}
const s=d.settings||{},st=d.stats||{};const mc=$('mainContent');
if(!silent)mc.innerHTML=`
<div class="header"><div><h2>${d.username?'@'+d.username:d.first_name||'Пользователь'}</h2><div class="uid">Telegram ID: ${d.telegram_id}${d.subscription_until?' · до '+d.subscription_until.substring(0,10):''}</div></div>
<div style="display:flex;gap:8px;flex-wrap:wrap">
<button class="btn btn-primary" onclick="botAction('start')" ${d.bot_running?'disabled':''}>▶ Запустить</button>
<button class="btn btn-danger" onclick="botAction('stop')" ${!d.bot_running?'disabled':''}>⏹ Стоп</button>
<button class="btn btn-sm btn-icon" onclick="renderUser()" data-tip="Обновить">🔄</button>
</div></div>
<div class="grid">
<div class="card"><div class="label">Доход всего</div><div class="value gold">${fmtMoney(an.income_all)}</div></div>
<div class="card"><div class="label">Сегодня</div><div class="value green">${fmtMoney(an.income_today)}</div></div>
<div class="card"><div class="label">Чистая прибыль</div><div class="value green">${fmtMoney(an.profit_all)}</div></div>
<div class="card"><div class="label">Прибыль сегодня</div><div class="value green">${fmtMoney(an.profit_today)}</div></div>
<div class="card"><div class="label">Заказов</div><div class="value">${st.total||0}</div></div>
<div class="card"><div class="label">В работе</div><div class="value">${(st.in_progress||0)+(st.pending||0)}</div></div>
<div class="card"><div class="label">Отзывы 5★</div><div class="value purple">${an.reviews_5star||0}</div></div>
<div class="card"><div class="label">Бот</div><div class="value sm">${d.bot_running?'🟢 Работает':'⚫ Стоп'}</div></div>
</div>
<div class="section"><div class="section-head"><h3>💳 Подписка</h3></div><div class="card">
<div class="form-row"><input type="number" id="subDays" placeholder="Дней" value="30" min="1" style="width:100px">
<button class="btn btn-success btn-sm" onclick="grantSub()">Выдать подписку</button>
<button class="btn btn-danger btn-sm" onclick="revokeSub()">Отозвать</button>
${d.is_banned?'<button class="btn btn-success btn-sm" onclick="unban()">Разбанить</button>':'<button class="btn btn-danger btn-sm" onclick="ban()">Забанить</button>'}
</div></div></div>
<div class="section"><div class="section-head"><h3>⚙️ Настройки</h3></div><div class="card" id="settingsPanel"></div></div>
<div class="section"><div class="section-head"><h3>🚀 Накрутка (товары)</h3><button class="btn btn-primary btn-sm" onclick="toggleBoostForm()">+ Добавить</button></div>
<div class="card" id="boostPanel"><div class="empty">Загрузка...</div></div>
<div class="card" id="boostForm" style="display:none;margin-top:12px">
<div class="boost-form">
<label>Тип</label><select id="boostType" onchange="onBoostTypeChange()"><option value="single">Одиночная</option><option value="combo">Комбо</option></select>
<label>Название на PlayerOK</label><input id="boostLabel" placeholder="Название лота">
<label>Фраза в лоте</label><input id="boostKeyword" placeholder="Ключевое слово в заказе">
<div id="boostSingleFields">
<label>Название услуги на Vex</label><input id="boostSvcLabel" placeholder="Просмотры">
<label>Vex ID</label><input id="boostSvcId" type="number" placeholder="123">
<label>Количество</label><input id="boostQty" type="number" value="1000">
</div>
<div id="boostComboFields" style="display:none"><div id="comboServicesList"></div>
<button type="button" class="btn btn-sm" onclick="addComboServiceRow()">+ Добавить услугу</button></div>
<div class="toggle-row" style="margin-top:10px"><span>Refill доступен</span><label class="switch"><input type="checkbox" id="boostRefill" checked><span class="slider"></span></label></div>
<div class="form-row"><button class="btn btn-success btn-sm" id="boostSaveBtn" onclick="saveBoost()">✓ Добавить услугу</button>
<button class="btn btn-sm" id="boostCancelEditBtn" style="display:none" onclick="cancelBoostEdit()">Отмена</button></div>
</div></div>
<div class="section"><div class="section-head"><h3>📦 Заказы</h3></div><div id="ordersPanel"><div class="empty">Загрузка...</div></div></div>
<div class="section"><h3>📊 Статус бота</h3><pre class="status-pre">${esc(d.status_text||'—')}</pre></div>`;
renderSettings(s);loadBoost();loadOrders();loadUsers()}
function esc(t){return String(t||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')}
function toggleBoostForm(){const f=$('boostForm');if(f)f.style.display=f.style.display==='none'?'block':'none';if(f&&f.style.display!=='none')onBoostTypeChange()}
let editingBoostKey=null;let boostItemsCache=[];
function onBoostTypeChange(){const t=$('boostType');if(!t)return;$('boostSingleFields').style.display=t.value==='single'?'block':'none';const combo=$('boostComboFields');combo.style.display=t.value==='combo'?'block':'none';if(t.value==='combo'){const list=$('comboServicesList');if(list&&list.children.length<2){list.innerHTML='';addComboServiceRow();addComboServiceRow()}}}
function addComboServiceRow(label='',sid='',qty=1000){const el=$('comboServicesList');if(!el)return;const idx=el.children.length;const row=document.createElement('div');row.className='combo-svc-row';row.innerHTML=`<div class="svc-row-head">Услуга ${idx+1}</div><input placeholder="Название услуги на Vex" class="svc-label" value="${esc(label)}"><input placeholder="Vex ID" type="number" class="svc-id" value="${sid||''}"><input placeholder="Количество" type="number" class="svc-qty" value="${qty||1000}">`;el.appendChild(row)}
function collectComboServices(){const el=$('comboServicesList');if(!el)return[];return[...el.querySelectorAll('.combo-svc-row')].map(row=>({label:(row.querySelector('.svc-label')?.value||'').trim(),service_id:+(row.querySelector('.svc-id')?.value||0),quantity:+(row.querySelector('.svc-qty')?.value||1)||1})).filter(s=>s.label&&s.service_id)}
function readBoostPayload(){const type=$('boostType')?.value||'single';const label=($('boostLabel')?.value||'').trim();const keyword=($('boostKeyword')?.value||'').trim();const refill_available=!!$('boostRefill')?.checked;if(type==='combo'){const services=collectComboServices();if(!label||!keyword||services.length<2)return null;return{combo:true,label,keyword,services,refill_available}}const service_id=+($('boostSvcId')?.value||0);const quantity=+($('boostQty')?.value||1)||1;if(!label||!keyword||!service_id)return null;return{label,keyword,service_id,quantity,refill_available}}
function resetBoostForm(){editingBoostKey=null;['boostLabel','boostKeyword','boostSvcLabel','boostSvcId'].forEach(id=>{const e=$(id);if(e)e.value=''});const q=$('boostQty');if(q)q.value='1000';const rf=$('boostRefill');if(rf)rf.checked=true;const t=$('boostType');if(t){t.value='single';onBoostTypeChange()}const list=$('comboServicesList');if(list)list.innerHTML='';const btn=$('boostSaveBtn');if(btn)btn.textContent='✓ Добавить услугу';const cancel=$('boostCancelEditBtn');if(cancel)cancel.style.display='none'}
function cancelBoostEdit(){resetBoostForm();const f=$('boostForm');if(f)f.style.display='none'}
function editBoost(key){const b=boostItemsCache.find(x=>x.config_key===key);if(!b)return;editingBoostKey=key;const f=$('boostForm');if(f)f.style.display='block';$('boostType').value=b.combo?'combo':'single';onBoostTypeChange();$('boostLabel').value=b.label||'';$('boostKeyword').value=b.keyword||'';if($('boostRefill'))$('boostRefill').checked=b.refill_available!==false;if(b.combo){const list=$('comboServicesList');if(list){list.innerHTML='';(b.services||[]).forEach(s=>addComboServiceRow(s.label||'',s.service_id||'',s.quantity||1000));if(list.children.length<2){addComboServiceRow();addComboServiceRow()}}}else{$('boostSvcId').value=b.service_id||'';$('boostQty').value=b.quantity||1000;const sl=$('boostSvcLabel');if(sl&&b.services&&b.services[0])sl.value=b.services[0].label||''}const btn=$('boostSaveBtn');if(btn)btn.textContent='✓ Сохранить';const cancel=$('boostCancelEditBtn');if(cancel)cancel.style.display='inline-block'}
function editBoostByIdx(i){const b=boostItemsCache[i];if(b)editBoost(b.config_key)}
function delBoostByIdx(i){const b=boostItemsCache[i];if(b)delBoost(b.config_key)}
async function loadBoost(){const el=$('boostPanel');if(!el)return;const items=await api('/api/user/'+selectedUid+'/boost');boostItemsCache=items||[];if(!items.length){el.innerHTML='<div class="empty">Нет услуг — добавьте одиночную или комбо</div>';return}
el.innerHTML=`<table><tr><th>Название</th><th>Фраза</th><th>Услуги</th><th>Refill</th><th></th></tr>
${items.map((b,i)=>`<tr><td>${esc(b.label)}${b.combo?'<span class="combo-tag">COMBO</span>':''}</td><td><code>${esc(b.keyword)}</code></td><td>${b.combo?esc(b.combo_summary||b.services?.length+' услуг'):'Vex '+b.service_id+' × '+b.quantity}</td>
<td>${b.refill_available!==false?'✅':'—'}</td>
<td><button type="button" class="btn btn-sm" onclick="editBoostByIdx(${i})">✎</button> <button type="button" class="btn btn-danger btn-sm" onclick="delBoostByIdx(${i})">✕</button></td></tr>`).join('')}</table>`}
async function saveBoost(){const body=readBoostPayload();if(!body)return toast('Заполните все поля (комбо — минимум 2 услуги)',false);
const url=editingBoostKey?'/api/user/'+selectedUid+'/boost/'+encodeURIComponent(editingBoostKey):'/api/user/'+selectedUid+'/boost';
const r=await api(url,{method:editingBoostKey?'PUT':'POST',body:JSON.stringify(body)});
toast(r.message||r.error,r.ok);if(r.ok){resetBoostForm();loadBoost();const f=$('boostForm');if(f)f.style.display='none'}}
async function delBoost(key){if(!confirm('Удалить услугу?'))return;const r=await api('/api/user/'+selectedUid+'/boost/'+encodeURIComponent(key),{method:'DELETE'});toast(r.message||r.error,r.ok);if(r.ok&&editingBoostKey===key)resetBoostForm();loadBoost()}
function renderSettings(s){const p=$('settingsPanel');if(!p)return;const t=[['auto_restore_sold','♻️ Восстановление проданных'],['auto_restore_expired','♻️ Восстановление истёкших'],['auto_restore_all','Все товары (не только список)'],['auto_bump_enabled','⬆️ Поднятие PREMIUM'],['auto_complete_deals','✅ Автоподтверждение сделок'],['auto_confirm_goods','Автоподтверждение товаров'],['auto_review_thanks','Благодарность за 5★ отзыв'],['refill_reminder_enabled','Напоминание refill (накрутка)'],['relist_ask_before','Спрашивать перед выставлением'],['enable_chat_viewing','Просмотр чатов'],['auto_confirm_links','Автоподтверждение ссылок']];
p.innerHTML=t.map(([k,l])=>`<div class="toggle-row"><span>${l}</span><label class="switch"><input type="checkbox" ${s[k]?'checked':''} onchange="setSetting('${k}',this.checked)"><span class="slider"></span></label></div>`).join('')+`<div class="toggle-row"><span>Refill через (дней)</span><input type="number" min="1" value="${s.refill_reminder_days||7}" style="width:80px" onchange="setSetting('refill_reminder_days',+this.value)"></div><div class="toggle-row"><span>Приоритет выставления</span><select onchange="setSetting('relist_priority',this.value)"><option value="free" ${s.relist_priority==='free'?'selected':''}>Бесплатно</option><option value="promotion" ${s.relist_priority==='promotion'?'selected':''}>Продвижение</option><option value="auto" ${s.relist_priority==='auto'?'selected':''}>Авто</option></select></div>`}
async function setSetting(k,v){const r=await api('/api/user/'+selectedUid+'/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({[k]:v})});toast(r.ok?'Сохранено':'Ошибка: '+(r.error||''),r.ok)}
async function botAction(a){const r=await api('/api/user/'+selectedUid+'/bot/'+a,{method:'POST'});toast(r.message||r.error,r.ok);renderUser();loadUsers()}
async function grantSub(){const days=+$('subDays').value||30;const r=await api('/api/user/'+selectedUid+'/subscription',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({days})});toast(r.message||r.error,r.ok);renderUser();loadUsers()}
async function revokeSub(){if(!confirm('Отозвать подписку?'))return;const r=await api('/api/user/'+selectedUid+'/subscription',{method:'DELETE'});toast(r.message||r.error,r.ok);renderUser();loadUsers()}
async function ban(){const r=await api('/api/user/'+selectedUid+'/ban',{method:'POST'});toast(r.message,r.ok);renderUser()}
async function unban(){const r=await api('/api/user/'+selectedUid+'/unban',{method:'POST'});toast(r.message,r.ok);renderUser()}
async function loadOrders(){const orders=await api('/api/user/'+selectedUid+'/orders');const el=$('ordersPanel');if(!el)return;if(!orders.length){el.innerHTML='<div class="empty">Нет заказов</div>';return}
const acts=[['confirm','✅'],['relist','🔄'],['relist_promo','📈'],['refill','♻️'],['cancel','❌'],['delete','🗑']];
el.innerHTML=`<table><tr><th>ID</th><th>Товар</th><th>Покупатель</th><th>Цена</th><th>Прибыль</th><th>⭐</th><th>Статус</th><th>Действия</th></tr>
${orders.map(o=>{const oid=o.playerok_order_id;const profit=o.net_profit!=null?fmtMoney(o.net_profit):'—';return `<tr><td><code>${oid.substring(0,8)}</code>${o.is_combo?'<span class="combo-tag">C</span>':''}</td><td>${esc(o.service_name||'—')}</td><td>${esc(o.seller_name||'—')}</td><td>${o.price||'—'}</td><td>${profit}</td><td>${o.review_rating?o.review_rating+'★':'—'}</td><td>${badge(o.status)}</td>
<td class="actions">${acts.map(([a,ic])=>`<button class="btn btn-sm btn-icon" data-tip="${TIPS[a]}" onclick="orderAct('${oid}','${a}')">${ic}</button>`).join('')}</td></tr>`}).join('')}</table>`}
async function orderAct(oid,a){const r=await api('/api/user/'+selectedUid+'/orders/'+encodeURIComponent(oid)+'/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:a})});toast(r.message||r.error,r.ok);loadOrders()}
async function renderAdmins(){const d=await api('/api/admins');const mc=$('mainContent');mc.innerHTML=`<div class="header"><h2>🛡 Администраторы</h2></div><div class="card admin-panel">
${(d.admins||[]).map(a=>`<div class="admin-item"><span>ID ${a.telegram_id} ${a.username?'(@'+a.username+')':''}</span>
<button class="btn btn-danger btn-sm" onclick="removeAdmin(${a.telegram_id})">Убрать</button></div>`).join('')||'<div class="empty">Нет админов</div>'}
<div class="form-row" style="margin-top:16px"><input id="newAdminId" placeholder="Telegram ID"><button class="btn btn-primary btn-sm" onclick="addAdmin()">+ Добавить админа</button></div></div>`}
async function addAdmin(){const id=+$('newAdminId').value;if(!id)return toast('Укажите ID',false);const r=await api('/api/admins',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({telegram_id:id})});toast(r.message||r.error,r.ok);renderAdmins();loadUsers()}
async function removeAdmin(id){if(!confirm('Убрать админа '+id+'?'))return;const r=await api('/api/admins/'+id,{method:'DELETE'});toast(r.message||r.error,r.ok);renderAdmins();loadUsers()}
if(TOKEN)localStorage.setItem('plrk_token',TOKEN);
setTab('dashboard');
</script></body></html>"""


_USER_DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PLRK — Мой бот</title>
<style>
:root{--bg:#090b10;--surface:#12151c;--surface2:#1a1f2b;--surface3:#222838;--border:#2e3548;--text:#eef0f4;--muted:#8b95a8;--accent:#5b9cf5;--accent2:#7c6cf0;--green:#3dd68c;--red:#f56565;--yellow:#f6c343;--purple:#b794f6;--radius:12px;--nav-h:64px}
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,system-ui,sans-serif;background:var(--bg);color:var(--text);min-height:100vh;padding-bottom:calc(var(--nav-h) + 16px)}
.topbar{padding:16px 20px;background:var(--surface);border-bottom:1px solid var(--border);display:flex;align-items:center;justify-content:space-between;position:sticky;top:0;z-index:10}
.topbar h1{font-size:1.05rem;background:linear-gradient(135deg,var(--accent),var(--accent2));-webkit-background-clip:text;-webkit-text-fill-color:transparent}
.topbar .sub{font-size:.72rem;color:var(--muted)}
.logout{background:none;border:1px solid var(--border);color:var(--muted);padding:6px 12px;border-radius:8px;cursor:pointer;font-size:.75rem}
main{padding:16px;max-width:720px;margin:0 auto}
.page{display:none}.page.active{display:block}
.grid{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-bottom:16px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:14px}
.card .label{font-size:.72rem;color:var(--muted);text-transform:uppercase}
.card .value{font-size:1.25rem;font-weight:700;margin-top:4px;color:var(--accent)}
.card .value.gold{color:var(--yellow)}.card .value.green{color:var(--green)}
.btn-row{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
.btn{padding:10px 16px;border-radius:var(--radius);border:none;cursor:pointer;font-size:.84rem;font-weight:600}
.btn-primary{background:linear-gradient(135deg,var(--accent),#4a7fd4);color:#fff}
.btn-danger{background:var(--red);color:#fff}
.btn-sm{padding:6px 10px;font-size:.75rem;border-radius:8px;background:var(--surface2);border:1px solid var(--border);color:var(--text);cursor:pointer}
.section{margin-bottom:20px}
.section h3{font-size:.78rem;color:var(--muted);text-transform:uppercase;letter-spacing:.05em;margin-bottom:10px}
table{width:100%;border-collapse:collapse;background:var(--surface);border-radius:var(--radius);overflow:hidden;border:1px solid var(--border);font-size:.8rem}
th,td{padding:9px 10px;text-align:left;border-bottom:1px solid var(--border)}
th{color:var(--muted);font-size:.7rem;background:var(--surface2)}
.badge{display:inline-block;padding:2px 8px;border-radius:5px;font-size:.65rem;font-weight:700}
.b-green{background:#1a3a28;color:var(--green)}.b-red{background:#3a1a1a;color:var(--red)}.b-yellow{background:#3a3018;color:var(--yellow)}.b-blue{background:#1a2840;color:var(--accent)}
.combo-tag{font-size:.6rem;background:#2a2040;color:var(--purple);padding:1px 5px;border-radius:4px;margin-left:4px}
.toggle-row{display:flex;align-items:center;justify-content:space-between;padding:11px 0;border-bottom:1px solid var(--border)}
.switch{position:relative;width:42px;height:22px;flex-shrink:0}
.switch input{opacity:0;width:0;height:0}
.slider{position:absolute;cursor:pointer;inset:0;background:var(--border);border-radius:22px;transition:.2s}
.slider:before{content:'';position:absolute;height:16px;width:16px;left:3px;bottom:3px;background:#fff;border-radius:50%;transition:.2s}
.switch input:checked+.slider{background:var(--accent)}
.switch input:checked+.slider:before{transform:translateX(20px)}
.boost-form label{display:block;font-size:.72rem;color:var(--muted);margin:8px 0 4px;text-transform:uppercase}
.boost-form input,.boost-form select{width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--surface2);color:var(--text);font-size:.85rem;margin-bottom:4px;outline:none}
.boost-form input:focus,.boost-form select:focus{border-color:var(--accent)}
.combo-svc-row{background:var(--surface2);border:1px solid var(--border);border-radius:10px;padding:10px;margin-bottom:8px}
.svc-row-head{font-size:.72rem;color:var(--purple);margin-bottom:6px;font-weight:600}
input[type=text],input[type=password],textarea.field,select{width:100%;padding:10px 12px;border-radius:10px;border:1px solid var(--border);background:var(--surface2);color:var(--text);font-size:.85rem;margin-bottom:8px;outline:none}
input:focus,textarea.field:focus{border-color:var(--accent)}
.status-pre{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:12px;font-size:.78rem;white-space:pre-wrap;color:var(--muted);max-height:200px;overflow-y:auto}
.empty{color:var(--muted);text-align:center;padding:32px;font-size:.88rem}
.nav{position:fixed;bottom:0;left:0;right:0;height:var(--nav-h);background:var(--surface);border-top:1px solid var(--border);display:flex;z-index:20}
.nav button{flex:1;border:none;background:none;color:var(--muted);font-size:.65rem;padding:8px 4px;cursor:pointer;display:flex;flex-direction:column;align-items:center;gap:3px}
.nav button .ic{font-size:1.2rem}
.nav button.active{color:var(--accent)}
.toast{position:fixed;bottom:calc(var(--nav-h)+12px);left:50%;transform:translateX(-50%);padding:12px 20px;border-radius:var(--radius);background:var(--surface2);border:1px solid var(--border);z-index:99;font-size:.85rem;max-width:90vw;display:none}
</style></head><body>
<div class="topbar"><div><h1>PLRK Bot</h1><div class="sub" id="userSub">...</div></div><button class="logout" onclick="logout()">Выйти</button></div>
<main>
<div class="page active" id="pageHome"><div class="btn-row">
<button class="btn btn-primary" id="btnStart" onclick="botAction('start')">▶ Запустить</button>
<button class="btn btn-danger" id="btnStop" onclick="botAction('stop')">⏹ Стоп</button>
<button class="btn btn-sm" onclick="loadBalance()">💰 Баланс</button>
</div>
<div class="section"><h3>📊 Статус бота</h3><pre class="status-pre" id="statusText">...</pre></div></div>
<div class="page" id="pageOrders"><div class="section"><h3>📦 Заказы</h3><div id="ordersPanel"><div class="empty">Загрузка...</div></div></div></div>
<div class="page" id="pageBoost"><div class="section"><h3>🚀 Услуги накрутки</h3><div id="boostPanel"><div class="empty">Загрузка...</div></div>
<div class="card boost-form" style="margin-top:12px">
<label>Тип</label><select id="boostType" onchange="onBoostTypeChange()"><option value="single">Одиночная</option><option value="combo">Комбо</option></select>
<label>Название на PlayerOK</label><input id="boostLabel" placeholder="Название лота">
<label>Фраза в лоте</label><input id="boostKeyword" placeholder="Ключевое слово в заказе">
<div id="boostSingleFields">
<label>Название услуги на Vex</label><input id="boostSvcLabel" placeholder="Просмотры">
<label>Vex ID</label><input id="boostSvcId" type="number" placeholder="123">
<label>Количество</label><input id="boostQty" type="number" value="1000">
</div>
<div id="boostComboFields" style="display:none"><div id="comboServicesList"></div>
<button type="button" class="btn-sm" onclick="addComboServiceRow()">+ Добавить услугу</button></div>
<div class="toggle-row" style="margin-top:10px"><span>Refill доступен</span><label class="switch"><input type="checkbox" id="boostRefill" checked><span class="slider"></span></label></div>
<button class="btn btn-primary" id="boostSaveBtn" style="margin-top:10px;width:100%" onclick="saveBoost()">+ Добавить</button>
<button class="btn btn-sm" id="boostCancelEditBtn" style="display:none;margin-top:8px;width:100%" onclick="cancelBoostEdit()">Отмена</button></div></div></div>
<div class="page" id="pageSettings"><div class="section"><h3>🔑 Ключи</h3><div class="card">
<label style="font-size:.75rem;color:var(--muted)">PlayerOK JWT</label><input type="password" id="inpJwt" placeholder="eyJ...">
<label style="font-size:.75rem;color:var(--muted)">Cookies (необязательно)</label><textarea id="inpCookies" rows="2" placeholder="только если JWT не работает"></textarea>
<label style="font-size:.75rem;color:var(--muted)">Vexboost API</label><input type="password" id="inpVex" placeholder="ключ или ключ|url">
<label style="font-size:.75rem;color:var(--muted)">Proxy (обязательно, по одному на строку)</label><textarea id="inpProxy" rows="3" placeholder="user:pass@host:port"></textarea>
<button class="btn btn-primary" style="width:100%;margin-top:8px" onclick="saveCreds()">💾 Сохранить ключи</button></div></div>
<div class="section"><h3>⚙️ Настройки</h3><div class="card" id="settingsPanel"></div></div>
<div class="section"><h3>✉️ Тексты покупателям</h3><div class="card" id="msgPanel"></div></div></div>
<div class="page" id="pageMore"><div class="section"><h3>💳 Подписка</h3><div class="card" id="subInfo">...</div></div>
<div class="section"><h3>👥 Рефералы</h3><div class="card" id="refInfo">...</div></div>
<div class="section"><h3>🔐 Веб-доступ</h3><div class="card"><p style="font-size:.82rem;color:var(--muted);line-height:1.5">ID и токен для входа на сайт. Токен также в Telegram: <b>🌐 Веб-панель</b></p>
<p style="margin-top:8px;font-size:.82rem">ID: <code id="webUid">—</code></p>
<p style="font-size:.82rem">Токен: <code id="webTok">—</code></p></div></div></div>
</main>
<nav class="nav">
<button class="active" onclick="showPage('home',this)"><span class="ic">🏠</span>Главная</button>
<button onclick="showPage('orders',this)"><span class="ic">📦</span>Заказы</button>
<button onclick="showPage('boost',this)"><span class="ic">🚀</span>Накрутка</button>
<button onclick="showPage('settings',this)"><span class="ic">⚙️</span>Настройки</button>
<button onclick="showPage('more',this)"><span class="ic">⋯</span>Ещё</button>
</nav>
<div class="toast" id="toast"></div>
<script>
const UID=localStorage.getItem('plrk_uid'),UTOKEN=localStorage.getItem('plrk_utoken');
if(!UID||!UTOKEN)location.href='/';
function apiHeaders(){return{'Content-Type':'application/json','Authorization':'Bearer '+UTOKEN,'X-User-Id':UID}}
async function api(path,opts={}){const r=await fetch(path+'?uid='+UID+'&utoken='+encodeURIComponent(UTOKEN),{...opts,headers:{...apiHeaders(),...(opts.headers||{})}});if(r.status===401){logout();return{};}return r.json()}
function toast(msg,ok=true){const t=document.getElementById('toast');t.textContent=msg;t.style.borderColor=ok?'var(--green)':'var(--red)';t.style.display='block';setTimeout(()=>t.style.display='none',3500)}
function logout(){localStorage.removeItem('plrk_uid');localStorage.removeItem('plrk_utoken');location.href='/'}
function esc(t){return String(t||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;')}
function fmtMoney(n){return new Intl.NumberFormat('ru-RU',{maximumFractionDigits:0}).format(n||0)+' ₽'}
function badge(st){const m={completed:'b-green',cancelled:'b-red',pending:'b-yellow',in_progress:'b-blue'};return `<span class="badge ${m[st]||'b-yellow'}">${st||'?'}</span>`}
function showPage(name,btn){document.querySelectorAll('.page').forEach(p=>p.classList.remove('active'));document.getElementById('page'+name.charAt(0).toUpperCase()+name.slice(1)).classList.add('active');document.querySelectorAll('.nav button').forEach(b=>b.classList.remove('active'));if(btn)btn.classList.add('active');
if(name==='orders')loadOrders();if(name==='boost')loadBoost();if(name==='settings')loadSettings();if(name==='more')loadMore()}
async function loadProfile(){const p=await api('/api/me/profile');if(p.error)return toast(p.error,false);
document.getElementById('userSub').textContent=(p.username?'@'+p.username:p.first_name||'ID '+p.telegram_id)+(p.subscription_active?' · ✅ подписка':' · ❌ нет подписки');
document.getElementById('btnStart').disabled=p.bot_running;document.getElementById('btnStop').disabled=!p.bot_running;
document.getElementById('statusText').textContent=p.status_text||'—';
document.getElementById('webUid').textContent=p.telegram_id;document.getElementById('webTok').textContent=p.web_token_masked||'***'}
function onBoostTypeChange(){const t=document.getElementById('boostType');if(!t)return;document.getElementById('boostSingleFields').style.display=t.value==='single'?'block':'none';const combo=document.getElementById('boostComboFields');combo.style.display=t.value==='combo'?'block':'none';if(t.value==='combo'){const list=document.getElementById('comboServicesList');if(list&&list.children.length<2){list.innerHTML='';addComboServiceRow();addComboServiceRow()}}}
let editingBoostKey=null;let boostItemsCache=[];
function addComboServiceRow(label='',sid='',qty=1000){const el=document.getElementById('comboServicesList');if(!el)return;const idx=el.children.length;const row=document.createElement('div');row.className='combo-svc-row';row.innerHTML=`<div class="svc-row-head">Услуга ${idx+1}</div><input placeholder="Название услуги на Vex" class="svc-label" value="${esc(label)}"><input placeholder="Vex ID" type="number" class="svc-id" value="${sid||''}"><input placeholder="Количество" type="number" class="svc-qty" value="${qty||1000}">`;el.appendChild(row)}
function collectComboServices(){const el=document.getElementById('comboServicesList');if(!el)return[];return[...el.querySelectorAll('.combo-svc-row')].map(row=>({label:(row.querySelector('.svc-label')?.value||'').trim(),service_id:+(row.querySelector('.svc-id')?.value||0),quantity:+(row.querySelector('.svc-qty')?.value||1)||1})).filter(s=>s.label&&s.service_id)}
function readBoostPayload(){const type=document.getElementById('boostType')?.value||'single';const label=(document.getElementById('boostLabel')?.value||'').trim();const keyword=(document.getElementById('boostKeyword')?.value||'').trim();const refill_available=!!document.getElementById('boostRefill')?.checked;if(type==='combo'){const services=collectComboServices();if(!label||!keyword||services.length<2)return null;return{combo:true,label,keyword,services,refill_available}}const service_id=+(document.getElementById('boostSvcId')?.value||0);const quantity=+(document.getElementById('boostQty')?.value||1)||1;if(!label||!keyword||!service_id)return null;return{label,keyword,service_id,quantity,refill_available}}
function resetBoostForm(){editingBoostKey=null;['boostLabel','boostKeyword','boostSvcLabel','boostSvcId'].forEach(id=>{const e=document.getElementById(id);if(e)e.value=''});const q=document.getElementById('boostQty');if(q)q.value='1000';const rf=document.getElementById('boostRefill');if(rf)rf.checked=true;const t=document.getElementById('boostType');if(t){t.value='single';onBoostTypeChange()}const list=document.getElementById('comboServicesList');if(list)list.innerHTML='';const btn=document.getElementById('boostSaveBtn');if(btn)btn.textContent='+ Добавить';const cancel=document.getElementById('boostCancelEditBtn');if(cancel)cancel.style.display='none'}
function cancelBoostEdit(){resetBoostForm()}
function editBoost(key){const b=boostItemsCache.find(x=>x.config_key===key);if(!b)return;editingBoostKey=key;document.getElementById('boostType').value=b.combo?'combo':'single';onBoostTypeChange();document.getElementById('boostLabel').value=b.label||'';document.getElementById('boostKeyword').value=b.keyword||'';const rf=document.getElementById('boostRefill');if(rf)rf.checked=b.refill_available!==false;if(b.combo){const list=document.getElementById('comboServicesList');if(list){list.innerHTML='';(b.services||[]).forEach(s=>addComboServiceRow(s.label||'',s.service_id||'',s.quantity||1000));if(list.children.length<2){addComboServiceRow();addComboServiceRow()}}}else{document.getElementById('boostSvcId').value=b.service_id||'';document.getElementById('boostQty').value=b.quantity||1000}const btn=document.getElementById('boostSaveBtn');if(btn)btn.textContent='✓ Сохранить';const cancel=document.getElementById('boostCancelEditBtn');if(cancel)cancel.style.display='inline-block';showPage('boost',document.querySelector('.nav button:nth-child(3)'))}
function editBoostByIdx(i){const b=boostItemsCache[i];if(b)editBoost(b.config_key)}
function delBoostByIdx(i){const b=boostItemsCache[i];if(b)delBoost(b.config_key)}
async function loadBoost(){const items=await api('/api/me/boost');boostItemsCache=items||[];const el=document.getElementById('boostPanel');
if(!items.length){el.innerHTML='<div class="empty">Нет услуг</div>';return}
el.innerHTML=`<table><tr><th>Название</th><th>Фраза</th><th>Vex</th><th>Refill</th><th></th></tr>
${items.map((b,i)=>`<tr><td>${esc(b.label)}${b.combo?'<span class="combo-tag">COMBO</span>':''}</td><td><code>${esc(b.keyword)}</code></td><td>${b.combo?esc(b.combo_summary||''):b.service_id+'×'+b.quantity}</td>
<td>${b.refill_available!==false?'✅':'—'}</td>
<td><button type="button" class="btn-sm" onclick="editBoostByIdx(${i})">✎</button> <button type="button" class="btn-sm" onclick="delBoostByIdx(${i})">✕</button></td></tr>`).join('')}</table>`}
async function saveBoost(){const body=readBoostPayload();if(!body)return toast('Заполните все поля (комбо — минимум 2 услуги)',false);
const url=editingBoostKey?'/api/me/boost/'+encodeURIComponent(editingBoostKey):'/api/me/boost';
const r=await api(url,{method:editingBoostKey?'PUT':'POST',body:JSON.stringify(body)});toast(r.message||r.error,r.ok);if(r.ok){resetBoostForm();loadBoost()}}
async function delBoost(key){if(!confirm('Удалить?'))return;const r=await api('/api/me/boost/'+encodeURIComponent(key),{method:'DELETE'});toast(r.message||r.error,r.ok);if(r.ok&&editingBoostKey===key)resetBoostForm();loadBoost()}
async function botAction(a){const r=await api('/api/me/bot/'+a,{method:'POST'});toast(r.message||r.error,r.ok);loadProfile()}
async function loadBalance(){const r=await api('/api/me/balance');toast(r.message||'Ошибка',r.ok)}
async function loadOrders(){const orders=await api('/api/me/orders');const el=document.getElementById('ordersPanel');
if(!orders.length){el.innerHTML='<div class="empty">Нет заказов</div>';return}
const acts=[['confirm','✅'],['relist','🔄'],['cancel','❌'],['delete','🗑']];
el.innerHTML=`<table><tr><th>ID</th><th>Товар</th><th>Цена</th><th>Прибыль</th><th>Статус</th><th></th></tr>
${orders.map(o=>{const oid=o.playerok_order_id;const profit=o.net_profit!=null?o.net_profit.toFixed(2)+' ₽':'—';return `<tr><td><code>${oid.substring(0,8)}</code>${o.is_combo?'<span class="combo-tag">C</span>':''}</td><td>${esc(o.service_name||'—')}</td><td>${o.price||'—'}</td><td>${profit}</td><td>${badge(o.status)}</td>
<td>${acts.map(([a,ic])=>`<button class="btn-sm" onclick="orderAct('${oid}','${a}')">${ic}</button>`).join(' ')}</td></tr>`}).join('')}</table>`}
async function orderAct(oid,a){const r=await api('/api/me/orders/'+encodeURIComponent(oid)+'/action',{method:'POST',body:JSON.stringify({action:a})});toast(r.message||r.error,r.ok);loadOrders()}
async function loadSettings(){const p=await api('/api/me/profile');const s=p.settings||{};
const proxies=(s.playerok_proxies&&s.playerok_proxies.length)?s.playerok_proxies.join('\\n'):(s.playerok_proxy||'');
const inp=document.getElementById('inpProxy');if(inp)inp.value=proxies;
const toggles=[['auto_restore_sold','♻️ Восстановление проданных'],['auto_confirm_goods','Автоподтверждение товаров'],['relist_ask_before','Спрашивать перед выставлением']];
document.getElementById('settingsPanel').innerHTML=toggles.map(([k,l])=>`<div class="toggle-row"><span>${l}</span><label class="switch"><input type="checkbox" ${s[k]?'checked':''} onchange="setSetting('${k}',this.checked)"><span class="slider"></span></label></div>`).join('')+
`<div class="toggle-row"><span>Приоритет выставления</span><select onchange="setSetting('relist_priority',this.value)"><option value="free" ${s.relist_priority==='free'?'selected':''}>Бесплатно</option><option value="promotion" ${s.relist_priority==='promotion'?'selected':''}>Продвижение</option><option value="auto" ${s.relist_priority==='auto'?'selected':''}>Авто</option></select></div>`;
const msgs=await api('/api/me/messages');const labels={welcome:'👋 Приветствие',accepted:'✅ Принятие',completed:'🎊 Завершение'};
document.getElementById('msgPanel').innerHTML=Object.entries(labels).map(([k,l])=>`<div style="margin-bottom:12px"><div style="font-size:.8rem;margin-bottom:4px">${l}</div><textarea class="field" rows="2" id="msg_${k}" placeholder="Свой текст или оставьте пустым для шаблона">${esc((msgs[k]||{}).custom||'')}</textarea><button class="btn-sm" onclick="saveMsg('${k}')">Сохранить</button></div>`).join('')}
async function setSetting(k,v){const r=await api('/api/me/settings',{method:'POST',body:JSON.stringify({[k]:v})});toast(r.ok?'Сохранено':r.error,r.ok)}
async function saveCreds(){const r=await api('/api/me/credentials',{method:'POST',body:JSON.stringify({cookies:document.getElementById('inpCookies').value,jwt:document.getElementById('inpJwt').value,vexboost_key:document.getElementById('inpVex').value,proxy:document.getElementById('inpProxy').value})});toast(r.message||r.error,r.ok)}
async function saveMsg(type){const custom=document.getElementById('msg_'+type).value;const r=await api('/api/me/messages/'+type,{method:'POST',body:JSON.stringify(custom?{mode:'custom',custom}:{mode:'preset',preset:1})});toast(r.message||r.error,r.ok)}
async function loadMore(){const p=await api('/api/me/profile');document.getElementById('subInfo').innerHTML=`<p style="font-size:.88rem">${p.subscription_active?'✅ Активна до <b>'+(p.subscription_until||'').substring(0,10)+'</b>':'❌ Нет активной подписки'}</p><p style="font-size:.78rem;color:var(--muted);margin-top:8px">Продление — в Telegram-боте 💳 Подписка</p>`;
const ref=await api('/api/me/referral');document.getElementById('refInfo').innerHTML=`<p style="font-size:.88rem">Приглашено: <b>${ref.count||0}</b> · Бонус: <b>+${ref.earned_days||0}</b> дн.</p><p style="font-size:.78rem;color:var(--muted);margin-top:6px">За каждого друга +${ref.bonus_days||0} дн. · ${esc(ref.channel||'')}</p>`}
loadProfile();setInterval(loadProfile,30000);
</script></body></html>"""


class DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _read_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/app":
            data = _USER_DASHBOARD_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)
            return

        if path in ("/", "/index.html"):
            if _check_admin_auth(self):
                data = _DASHBOARD_HTML.encode("utf-8")
            else:
                data = _LOGIN_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/me/profile":
            uid = _auth_required_user(self)
            if uid is None:
                return
            detail = _user_detail(uid)
            db = _DashboardState.user_db
            token = db.get_or_create_web_token(uid) if db else ""
            masked = (token[:4] + "…" + token[-4:]) if len(token) > 10 else "***"
            detail["web_token_masked"] = masked
            _json_response(self, 200, detail)
            return

        if path == "/api/me/analytics":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _user_analytics(uid))
            return

        if path == "/api/me/balance":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _get_balance(uid))
            return

        if path == "/api/me/orders":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _list_orders(uid))
            return

        if path == "/api/me/boost":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _list_boost(uid))
            return

        if path == "/api/me/messages":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _get_messages(uid))
            return

        if path == "/api/me/referral":
            uid = _auth_required_user(self)
            if uid is None:
                return
            _json_response(self, 200, _user_referral_info(uid))
            return

        if path.startswith("/api/") and _auth_required_admin(self):
            return

        db = _DashboardState.user_db

        if path == "/api/analytics":
            _json_response(self, 200, _global_analytics())
            return

        if path == "/api/users":
            q = (qs.get("q") or [""])[0]
            users = db.search_users(q, 200) if db and q else (db.list_users(200) if db else [])
            _json_response(self, 200, {"users": [_user_row(u) for u in users]})
            return

        if path == "/api/admins":
            admin_ids = _get_admin_ids()
            admins = []
            for aid in admin_ids:
                u = db.get_user(aid) if db else None
                admins.append({
                    "telegram_id": aid,
                    "username": (u or {}).get("username", ""),
                })
            _json_response(self, 200, {"admins": admins})
            return

        if path == "/api/stats":
            users = db.list_users(100) if db else []
            active_subs = sum(1 for u in users if db.is_subscription_active(u["telegram_id"]))
            running = sum(
                1 for u in users
                if _get_manager(u["telegram_id"]) and _get_manager(u["telegram_id"]).is_running()
            )
            _json_response(self, 200, {
                "users": len(users),
                "active_subscriptions": active_subs,
                "running_bots": running,
            })
            return

        m = re.match(r"^/api/user/(\d+)$", path)
        if m:
            _json_response(self, 200, _user_detail(int(m.group(1))))
            return

        m = re.match(r"^/api/user/(\d+)/analytics$", path)
        if m:
            _json_response(self, 200, _user_analytics(int(m.group(1))))
            return

        m = re.match(r"^/api/user/(\d+)/orders$", path)
        if m:
            _json_response(self, 200, _list_orders(int(m.group(1))))
            return

        m = re.match(r"^/api/user/(\d+)/boost$", path)
        if m:
            _json_response(self, 200, _list_boost(int(m.group(1))))
            return

        self.send_error(404)

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._read_body()

        if path == "/api/auth/user":
            db = _DashboardState.user_db
            try:
                uid = int(body.get("uid", 0))
            except (TypeError, ValueError):
                uid = 0
            token = (body.get("token") or "").strip()
            if not db or not uid or not db.verify_web_token(uid, token):
                _json_response(self, 401, {"ok": False, "error": "Неверный ID или токен"})
                return
            user = db.get_user(uid)
            if not user or user.get("is_banned"):
                _json_response(self, 403, {"ok": False, "error": "Доступ заблокирован"})
                return
            if not db.is_subscription_active(uid) and not EnvConfig.is_super_admin(uid):
                _json_response(self, 403, {"ok": False, "error": "Нужна активная подписка"})
                return
            _json_response(self, 200, {
                "ok": True,
                "uid": uid,
                "username": user.get("username") or "",
                "first_name": user.get("first_name") or "",
                "subscription_active": db.is_subscription_active(uid),
            })
            return

        m = re.match(r"^/api/me/bot/(start|stop)$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            mgr = _get_manager(uid)
            if not mgr:
                _json_response(self, 404, {"ok": False, "error": "not found"})
                return
            ok, msg = mgr.start() if m.group(1) == "start" else mgr.stop()
            _json_response(self, 200, {"ok": ok, "message": msg})
            return

        m = re.match(r"^/api/me/settings$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _update_settings(uid, body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/me/credentials$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _update_credentials(uid, body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/me/boost$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _add_boost(uid, body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/me/orders/([^/]+)/action$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _user_order_action(uid, m.group(1), body.get("action", ""))
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/me/messages/(\w+)$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _update_message(uid, m.group(1), body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        if path.startswith("/api/") and _auth_required_admin(self):
            return
        db = _DashboardState.user_db

        m = re.match(r"^/api/user/(\d+)/bot/(start|stop)$", path)
        if m:
            mgr = _get_manager(int(m.group(1)))
            if not mgr:
                _json_response(self, 404, {"ok": False, "error": "not found"})
                return
            ok, msg = mgr.start() if m.group(2) == "start" else mgr.stop()
            _json_response(self, 200, {"ok": ok, "message": msg})
            return

        m = re.match(r"^/api/user/(\d+)/settings$", path)
        if m:
            result = _update_settings(int(m.group(1)), body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/user/(\d+)/boost$", path)
        if m:
            result = _add_boost(int(m.group(1)), body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/user/(\d+)/orders/([^/]+)/action$", path)
        if m:
            result = _order_action(int(m.group(1)), m.group(2), body.get("action", ""))
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/user/(\d+)/subscription$", path)
        if m:
            uid = int(m.group(1))
            days = int(body.get("days", 30))
            db.ensure_user(uid)
            until = db.grant_days(uid, days)
            _json_response(self, 200, {"ok": True, "message": f"Подписка до {until[:10]}"})
            return

        m = re.match(r"^/api/user/(\d+)/(ban|unban)$", path)
        if m:
            uid, action = int(m.group(1)), m.group(2)
            db.set_banned(uid, action == "ban")
            msg = "Забанен" if action == "ban" else "Разбанен"
            _json_response(self, 200, {"ok": True, "message": msg})
            return

        if path == "/api/admins":
            uid = int(body.get("telegram_id", 0))
            if not uid:
                _json_response(self, 400, {"ok": False, "error": "telegram_id required"})
                return
            db.ensure_user(uid)
            ids = _get_admin_ids()
            if uid not in ids:
                ids.append(uid)
                _save_admin_ids(ids)
            _json_response(self, 200, {"ok": True, "message": f"Админ {uid} добавлен"})
            return

        self.send_error(404)

    def do_PUT(self):
        path = urlparse(self.path).path
        body = self._read_body()

        m = re.match(r"^/api/me/boost/([^/]+)$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _update_boost(uid, unquote(m.group(1)), body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        if path.startswith("/api/") and _auth_required_admin(self):
            return

        m = re.match(r"^/api/user/(\d+)/boost/([^/]+)$", path)
        if m:
            result = _update_boost(int(m.group(1)), unquote(m.group(2)), body)
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        self.send_error(404)

    def do_DELETE(self):
        path = urlparse(self.path).path

        m = re.match(r"^/api/me/boost/([^/]+)$", path)
        if m:
            uid = _auth_required_user(self)
            if uid is None:
                return
            result = _remove_boost(uid, unquote(m.group(1)))
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        if path.startswith("/api/") and _auth_required_admin(self):
            return
        db = _DashboardState.user_db

        m = re.match(r"^/api/user/(\d+)/subscription$", path)
        if m:
            db.revoke_subscription(int(m.group(1)))
            _json_response(self, 200, {"ok": True, "message": "Подписка отозвана"})
            return

        m = re.match(r"^/api/user/(\d+)/boost/([^/]+)$", path)
        if m:
            result = _remove_boost(int(m.group(1)), unquote(m.group(2)))
            _json_response(self, 200 if result.get("ok") else 400, result)
            return

        m = re.match(r"^/api/admins/(\d+)$", path)
        if m:
            uid = int(m.group(1))
            ids = [x for x in _get_admin_ids() if x != uid]
            _save_admin_ids(ids)
            _json_response(self, 200, {"ok": True, "message": f"Админ {uid} убран"})
            return

        self.send_error(404)


_server: Optional[HTTPServer] = None


def start_web_panel(user_db, registry, host: str = None, port: int = None):
    global _server
    _DashboardState.user_db = user_db
    _DashboardState.registry = registry
    host = host or EnvConfig.web_host
    port = port or EnvConfig.web_port

    def _run():
        global _server
        _server = HTTPServer((host, port), DashboardHandler)
        print(f"🌐 Web-панель: http://{host}:{port}")
        _server.serve_forever()

    t = threading.Thread(target=_run, daemon=True, name="WebPanel")
    t.start()
    return t
