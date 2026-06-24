#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""База пользователей, подписок и платежей."""

import copy
import json
import secrets
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from config_manager import DEFAULT_CONFIG, deep_merge
from env_config import EnvConfig
from security import decrypt, encrypt
from subscription import REFERRAL_BONUS_DAYS, extend_subscription


class UserDatabase:
    def __init__(self, db_path: Path = EnvConfig.USERS_DB):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def init_db(self):
        conn = sqlite3.connect(self.db_path)
        c = conn.cursor()
        c.execute("""
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                subscription_until TEXT,
                trial_used INTEGER DEFAULT 0,
                channel_bonus_used INTEGER DEFAULT 0,
                is_banned INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS user_secrets (
                telegram_id INTEGER PRIMARY KEY,
                playerok_jwt_enc TEXT,
                vexboost_key_enc TEXT,
                vexboost_url TEXT DEFAULT 'https://vexboost.ru/api/v2',
                FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS user_configs (
                telegram_id INTEGER PRIMARY KEY,
                config_json TEXT NOT NULL,
                FOREIGN KEY (telegram_id) REFERENCES users(telegram_id)
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                plan_id TEXT NOT NULL,
                amount INTEGER NOT NULL,
                status TEXT DEFAULT 'pending',
                proof_text TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                resolved_at TEXT,
                resolved_by INTEGER
            )
        """)
        c.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                referred_id INTEGER NOT NULL UNIQUE,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self._migrate_users(c)
        self._migrate_payments(c)
        self._migrate_referrals(c)
        conn.commit()
        conn.close()

    def _migrate_referrals(self, c):
        c.execute("PRAGMA table_info(referrals)")
        cols = {row[1] for row in c.fetchall()}
        if "rewarded" not in cols:
            c.execute("ALTER TABLE referrals ADD COLUMN rewarded INTEGER DEFAULT 0")

    def _migrate_payments(self, c):
        c.execute("PRAGMA table_info(payments)")
        cols = {row[1] for row in c.fetchall()}
        if "crypto_invoice_id" not in cols:
            c.execute("ALTER TABLE payments ADD COLUMN crypto_invoice_id INTEGER")

    def _migrate_users(self, c):
        c.execute("PRAGMA table_info(users)")
        cols = {row[1] for row in c.fetchall()}
        if "referred_by" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN referred_by INTEGER")
        if "expiry_warned" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN expiry_warned INTEGER DEFAULT 0")
        if "web_token" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN web_token TEXT")

    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def user_dir(self, telegram_id: int) -> Path:
        d = EnvConfig.DATA_DIR / "users" / str(telegram_id)
        d.mkdir(parents=True, exist_ok=True)
        return d

    def orders_db_path(self, telegram_id: int) -> str:
        return str(self.user_dir(telegram_id) / "orders.db")

    def ensure_user(
        self,
        telegram_id: int,
        username: str = "",
        first_name: str = "",
        referred_by: Optional[int] = None,
    ) -> dict:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = c.fetchone()
        if not row:
            c.execute(
                "INSERT INTO users (telegram_id, username, first_name, referred_by) VALUES (?, ?, ?, ?)",
                (telegram_id, username or "", first_name or "", referred_by),
            )
            default_cfg = copy.deepcopy(DEFAULT_CONFIG)
            default_cfg.pop("telegram", None)
            default_cfg.pop("playerok_jwt_token", None)
            default_cfg["vexboost"] = {"api_key": "", "api_url": "https://vexboost.ru/api/v2"}
            c.execute(
                "INSERT INTO user_configs (telegram_id, config_json) VALUES (?, ?)",
                (telegram_id, json.dumps(default_cfg, ensure_ascii=False)),
            )
            c.execute("INSERT INTO user_secrets (telegram_id) VALUES (?)", (telegram_id,))
            conn.commit()
            conn.close()
            if EnvConfig.is_super_admin(telegram_id):
                self.grant_days(telegram_id, 3650)
            elif referred_by and referred_by != telegram_id:
                self._process_referral(referred_by, telegram_id)
            return self.get_user(telegram_id) or {}

        c.execute(
            "UPDATE users SET username = ?, first_name = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (username or row["username"], first_name or row["first_name"], telegram_id),
        )
        conn.commit()
        conn.close()
        return dict(row)

    def _process_referral(self, referrer_id: int, referred_id: int) -> bool:
        if not self.get_user(referrer_id):
            return False
        conn = self._conn()
        c = conn.cursor()
        try:
            c.execute(
                "INSERT INTO referrals (referrer_id, referred_id) VALUES (?, ?)",
                (referrer_id, referred_id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            return False
        conn.close()
        return True

    def get_pending_referral(self, referred_id: int) -> Optional[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "SELECT * FROM referrals WHERE referred_id = ? AND rewarded = 0",
            (referred_id,),
        )
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None

    def complete_referral_reward(self, referred_id: int) -> Optional[int]:
        ref = self.get_pending_referral(referred_id)
        if not ref:
            return None
        referrer_id = ref["referrer_id"]
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE referrals SET rewarded = 1 WHERE referred_id = ? AND rewarded = 0",
            (referred_id,),
        )
        if c.rowcount == 0:
            conn.close()
            return None
        conn.commit()
        conn.close()
        self.grant_days(referrer_id, REFERRAL_BONUS_DAYS)
        return referrer_id

    def get_referral_stats(self, telegram_id: int) -> dict:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM referrals WHERE referrer_id = ?", (telegram_id,))
        count = c.fetchone()[0]
        c.execute(
            "SELECT COUNT(*) FROM referrals WHERE referrer_id = ? AND rewarded = 1",
            (telegram_id,),
        )
        rewarded = c.fetchone()[0]
        conn.close()
        return {"count": count, "bonus_days": rewarded * REFERRAL_BONUS_DAYS}

    def get_referral_link(self, bot_username: str, telegram_id: int) -> str:
        user = bot_username.lstrip("@")
        return f"https://t.me/{user}?start=ref_{telegram_id}"

    def reset_expiry_warned(self, telegram_id: int):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET expiry_warned = 0 WHERE telegram_id = ?",
            (telegram_id,),
        )
        conn.commit()
        conn.close()

    def mark_expiry_warned(self, telegram_id: int):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET expiry_warned = 1 WHERE telegram_id = ?",
            (telegram_id,),
        )
        conn.commit()
        conn.close()

    def get_users_expiring_within_hours(self, hours: int = 24) -> List[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            """SELECT * FROM users
               WHERE subscription_until IS NOT NULL
               AND expiry_warned = 0
               AND is_banned = 0"""
        )
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        now = datetime.utcnow()
        result = []
        for u in rows:
            try:
                until = datetime.fromisoformat(u["subscription_until"])
                delta = (until - now).total_seconds() / 3600
                if 0 < delta <= hours:
                    result.append(u)
            except ValueError:
                pass
        return result

    def get_user(self, telegram_id: int) -> Optional[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None

    def is_subscription_active(self, telegram_id: int) -> bool:
        user = self.get_user(telegram_id)
        if not user or user.get("is_banned"):
            return False
        until = user.get("subscription_until")
        if not until:
            return False
        try:
            return datetime.fromisoformat(until) > datetime.utcnow()
        except ValueError:
            return False

    def grant_days(self, telegram_id: int, days: int) -> str:
        user = self.get_user(telegram_id)
        until = extend_subscription(
            user.get("subscription_until") if user else None, days
        )
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET subscription_until = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (until, telegram_id),
        )
        conn.commit()
        conn.close()
        self.reset_expiry_warned(telegram_id)
        return until

    def revoke_subscription(self, telegram_id: int):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET subscription_until = NULL, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (telegram_id,),
        )
        conn.commit()
        conn.close()

    def set_banned(self, telegram_id: int, banned: bool = True):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET is_banned = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (1 if banned else 0, telegram_id),
        )
        conn.commit()
        conn.close()

    def mark_trial_used(self, telegram_id: int):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET trial_used = 1, channel_bonus_used = 1, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (telegram_id,),
        )
        conn.commit()
        conn.close()

    def can_use_channel_trial(self, telegram_id: int) -> bool:
        user = self.get_user(telegram_id)
        if not user:
            return True
        return not user.get("channel_bonus_used")

    def load_config(self, telegram_id: int) -> dict:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT config_json FROM user_configs WHERE telegram_id = ?", (telegram_id,))
        row = c.fetchone()
        c.execute(
            "SELECT playerok_jwt_enc, vexboost_key_enc, vexboost_url FROM user_secrets WHERE telegram_id = ?",
            (telegram_id,),
        )
        sec = c.fetchone()
        conn.close()

        cfg = copy.deepcopy(DEFAULT_CONFIG)
        if row:
            stored = json.loads(row["config_json"])
            cfg = deep_merge(cfg, stored)
        cfg.pop("telegram", None)
        if sec:
            cfg["playerok_jwt_token"] = decrypt(sec["playerok_jwt_enc"] or "")
            cfg["vexboost"] = {
                "api_key": decrypt(sec["vexboost_key_enc"] or ""),
                "api_url": sec["vexboost_url"] or "https://vexboost.ru/api/v2",
            }
        return cfg

    def save_config(self, telegram_id: int, config: dict):
        stored = copy.deepcopy(config)
        jwt = stored.pop("playerok_jwt_token", "")
        vex = stored.pop("vexboost", {})
        vex_key = vex.get("api_key", "")
        vex_url = vex.get("api_url", "https://vexboost.ru/api/v2")

        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE user_configs SET config_json = ? WHERE telegram_id = ?",
            (json.dumps(stored, ensure_ascii=False, indent=2), telegram_id),
        )
        c.execute(
            """INSERT INTO user_secrets (telegram_id, playerok_jwt_enc, vexboost_key_enc, vexboost_url)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(telegram_id) DO UPDATE SET
                 playerok_jwt_enc = excluded.playerok_jwt_enc,
                 vexboost_key_enc = excluded.vexboost_key_enc,
                 vexboost_url = excluded.vexboost_url""",
            (telegram_id, encrypt(jwt), encrypt(vex_key), vex_url),
        )
        conn.commit()
        conn.close()

    def create_payment(
        self,
        telegram_id: int,
        plan_id: str,
        amount: int,
        crypto_invoice_id: Optional[int] = None,
    ) -> int:
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            """INSERT INTO payments (telegram_id, plan_id, amount, status, crypto_invoice_id)
               VALUES (?, ?, ?, 'pending', ?)""",
            (telegram_id, plan_id, amount, crypto_invoice_id),
        )
        pid = c.lastrowid
        conn.commit()
        conn.close()
        return pid

    def get_payment(self, payment_id: int) -> Optional[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT * FROM payments WHERE id = ?", (payment_id,))
        row = c.fetchone()
        conn.close()
        return dict(row) if row else None

    def set_payment_proof(self, payment_id: int, proof: str):
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE payments SET proof_text = ?, status = 'review' WHERE id = ?",
            (proof[:2000], payment_id),
        )
        conn.commit()
        conn.close()

    def approve_crypto_payment(self, payment_id: int) -> Optional[int]:
        pay = self.get_payment(payment_id)
        if not pay or pay["status"] != "pending":
            return None
        from subscription import PLANS
        days = PLANS.get(pay["plan_id"], {}).get("days", 0)
        if days <= 0:
            return None
        uid = pay["telegram_id"]
        self.grant_days(uid, days)
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            """UPDATE payments SET status = 'approved', resolved_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (payment_id,),
        )
        conn.commit()
        conn.close()
        return uid

    def get_pending_crypto_payments(self, limit: int = 50) -> List[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            """SELECT * FROM payments
               WHERE status = 'pending' AND crypto_invoice_id IS NOT NULL
               ORDER BY created_at DESC LIMIT ?""",
            (limit,),
        )
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows

    def list_users(self, limit: int = 50) -> List[dict]:
        conn = self._conn()
        c = conn.cursor()
        c.execute("SELECT * FROM users ORDER BY created_at DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows

    def search_users(self, query: str, limit: int = 50) -> List[dict]:
        """Поиск по telegram_id, username, first_name."""
        q = (query or "").strip()
        if not q:
            return self.list_users(limit)
        conn = self._conn()
        c = conn.cursor()
        if q.isdigit():
            c.execute(
                """SELECT * FROM users
                   WHERE CAST(telegram_id AS TEXT) LIKE ?
                      OR username LIKE ?
                      OR first_name LIKE ?
                   ORDER BY created_at DESC LIMIT ?""",
                (f"%{q}%", f"%{q}%", f"%{q}%", limit),
            )
        else:
            like = f"%{q}%"
            c.execute(
                """SELECT * FROM users
                   WHERE username LIKE ? OR first_name LIKE ?
                   ORDER BY created_at DESC LIMIT ?""",
                (like, like, limit),
            )
        rows = [dict(r) for r in c.fetchall()]
        conn.close()
        return rows

    def user_has_credentials(self, telegram_id: int) -> bool:
        cfg = self.load_config(telegram_id)
        return bool(cfg.get("playerok_jwt_token") and cfg.get("vexboost", {}).get("api_key"))

    def get_or_create_web_token(self, telegram_id: int) -> str:
        user = self.get_user(telegram_id)
        if user and user.get("web_token"):
            return user["web_token"]
        token = secrets.token_urlsafe(24)
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET web_token = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (token, telegram_id),
        )
        conn.commit()
        conn.close()
        return token

    def verify_web_token(self, telegram_id: int, token: str) -> bool:
        if not token:
            return False
        user = self.get_user(telegram_id)
        if not user:
            return False
        return (user.get("web_token") or "") == token

    def regenerate_web_token(self, telegram_id: int) -> str:
        token = secrets.token_urlsafe(24)
        conn = self._conn()
        c = conn.cursor()
        c.execute(
            "UPDATE users SET web_token = ?, updated_at = CURRENT_TIMESTAMP WHERE telegram_id = ?",
            (token, telegram_id),
        )
        conn.commit()
        conn.close()
        return token
