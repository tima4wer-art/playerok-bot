import sqlite3
import json
import re
import os
from datetime import datetime
from typing import Optional, List, Dict, Any

class OrderDatabase:
    _initialized_paths: set = set()

    def __init__(self, db_path: str = 'orders.db'):
        self.db_path = os.path.normpath(os.path.abspath(db_path))
        self.init_db()
    
    def init_db(self):
        """Инициализация БД"""
        first_init = self.db_path not in OrderDatabase._initialized_paths
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playerok_order_id TEXT UNIQUE NOT NULL,
                vexboost_order_id INTEGER,
                seller_name TEXT,
                service_name TEXT,
                quantity INTEGER,
                vexboost_quantity INTEGER,
                link TEXT,
                price TEXT,
                status TEXT DEFAULT 'pending',
                order_type TEXT DEFAULT 'boost',
                item_id TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        self._migrate_columns(cursor)
        
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playerok_order_id TEXT NOT NULL,
                messages TEXT,
                last_update TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (playerok_order_id) REFERENCES orders(playerok_order_id)
            )
        ''')
        
        conn.commit()
        conn.close()
        if first_init:
            OrderDatabase._initialized_paths.add(self.db_path)

    def _migrate_columns(self, cursor):
        cursor.execute("PRAGMA table_info(orders)")
        cols = {row[1] for row in cursor.fetchall()}
        if "order_type" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN order_type TEXT DEFAULT 'boost'")
        if "vexboost_quantity" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN vexboost_quantity INTEGER")
        if "item_id" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN item_id TEXT")
        if "last_refill_msg_id" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN last_refill_msg_id TEXT")
        if "refill_count" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN refill_count INTEGER DEFAULT 0")
        if "last_id_msg_id" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN last_id_msg_id TEXT")
        if "relist_pending" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN relist_pending INTEGER DEFAULT 0")
        if "review_rating" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN review_rating INTEGER")
        if "review_text" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN review_text TEXT")
        if "review_thanked_at" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN review_thanked_at TIMESTAMP")
        if "last_refill_reminder_at" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN last_refill_reminder_at TIMESTAMP")
        if "refill_reminder_count" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN refill_reminder_count INTEGER DEFAULT 0")
        if "combo_services" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN combo_services TEXT")
        if "is_combo" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN is_combo INTEGER DEFAULT 0")
        if "completed_at" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN completed_at TIMESTAMP")
        if "link_requested_at" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN link_requested_at TIMESTAMP")
        if "boost_config_key" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN boost_config_key TEXT")
        if "sale_price" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN sale_price REAL")
        if "sale_commission" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN sale_commission REAL")
        if "premium_fee" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN premium_fee REAL")
        if "withdrawal_fee" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN withdrawal_fee REAL")
        if "vexboost_cost" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN vexboost_cost REAL")
        if "net_profit" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN net_profit REAL")
        if "relist_mode" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN relist_mode TEXT")
        if "profit_calculated_at" not in cols:
            cursor.execute("ALTER TABLE orders ADD COLUMN profit_calculated_at TIMESTAMP")
    
    def add_order(
        self,
        playerok_id: str,
        seller: str,
        service: str,
        quantity: int,
        price: str,
        order_type: str = "boost",
        vexboost_quantity: Optional[int] = None,
        item_id: Optional[str] = None,
        status: str = "pending",
        is_combo: bool = False,
        combo_services: Optional[List[Dict[str, Any]]] = None,
        boost_config_key: Optional[str] = None,
    ) -> bool:
        """Добавить новый заказ"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            combo_json = json.dumps(combo_services or [], ensure_ascii=False) if is_combo else None
            cursor.execute('''
                INSERT INTO orders 
                (playerok_order_id, seller_name, service_name, quantity,
                 vexboost_quantity, price, status, order_type, item_id,
                 is_combo, combo_services, boost_config_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                playerok_id, seller, service, quantity,
                vexboost_quantity, price, status, order_type, item_id,
                1 if is_combo else 0, combo_json, boost_config_key,
            ))
            
            conn.commit()
            conn.close()
            print(f"✅ Заказ #{playerok_id} добавлен в БД")
            return True
        except sqlite3.IntegrityError:
            print(f"⚠️ Заказ #{playerok_id} уже существует")
            return False
        except Exception as e:
            print(f"❌ Ошибка добавления заказа: {e}")
            return False
    
    def update_order(self, playerok_id: str, vexboost_id: int, 
                     link: str, status: str = 'in_progress') -> bool:
        """Обновить данные заказа"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE orders 
                SET vexboost_order_id = ?, link = ?, status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE playerok_order_id = ?
            ''', (vexboost_id, link, status, playerok_id))
            
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка обновления заказа: {e}")
            return False

    def record_link_requested(self, playerok_id: str) -> bool:
        """Зафиксировать момент запроса ссылки у покупателя."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET link_requested_at = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE playerok_order_id = ?""",
                (datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S") + "Z", playerok_id),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка record_link_requested: {e}")
            return False
    
    def get_order(self, playerok_id: str) -> Optional[Dict[str, Any]]:
        """Получить заказ по ID"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute('SELECT * FROM orders WHERE playerok_order_id = ?', (playerok_id,))
            row = cursor.fetchone()
            conn.close()
            
            if row:
                return dict(row)
            return None
        except Exception as e:
            print(f"❌ Ошибка получения заказа: {e}")
            return None
    
    def get_pending_orders(self) -> List[Dict[str, Any]]:
        """Заказы накрутки, ожидающие ссылку"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute(
                "SELECT * FROM orders WHERE status = ? AND order_type = ?",
                ("pending", "boost"),
            )
            rows = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка получения заказов: {e}")
            return []
    
    def get_in_progress_orders(self) -> List[Dict[str, Any]]:
        """Заказы накрутки в работе на Vexboost"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            
            cursor.execute(
                "SELECT * FROM orders WHERE status = ? AND order_type = ?",
                ("in_progress", "boost"),
            )
            rows = cursor.fetchall()
            conn.close()
            
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка получения заказов: {e}")
            return []
    
    def get_all_orders(self, limit: int = 20) -> List[Dict[str, Any]]:
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                'SELECT * FROM orders ORDER BY created_at DESC LIMIT ?', (limit,)
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return []

    def get_stats(self) -> Dict[str, int]:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('SELECT COUNT(*) FROM orders')
            total = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status='pending'")
            pending = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status='in_progress'")
            in_progress = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status='completed'")
            completed = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE status='cancelled'")
            cancelled = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE order_type='goods'")
            goods = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM orders WHERE order_type='boost'")
            boost = cursor.fetchone()[0]
            conn.close()
            return {
                "total": total,
                "pending": pending,
                "in_progress": in_progress,
                "completed": completed,
                "cancelled": cancelled,
                "goods": goods,
                "boost": boost,
            }
        except Exception:
            return {
                "total": 0, "pending": 0, "in_progress": 0,
                "completed": 0, "cancelled": 0, "goods": 0, "boost": 0,
            }

    def get_today_stats(self) -> Dict[str, Any]:
        """Статистика за сегодня: заказы и доход."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """SELECT COUNT(*) FROM orders
                   WHERE date(created_at) = date('now', 'localtime')"""
            )
            orders_today = cursor.fetchone()[0]
            cursor.execute(
                """SELECT COUNT(*) FROM orders
                   WHERE status = 'completed'
                   AND date(updated_at) = date('now', 'localtime')"""
            )
            completed_today = cursor.fetchone()[0]
            cursor.execute(
                """SELECT price FROM orders
                   WHERE status = 'completed'
                   AND date(updated_at) = date('now', 'localtime')"""
            )
            income = 0.0
            for (price,) in cursor.fetchall():
                try:
                    num = re.sub(r"[^\d.,]", "", str(price or "0")).replace(",", ".")
                    if num:
                        income += float(num.split(".")[0] if "." in num else num)
                except ValueError:
                    pass
            conn.close()
            return {
                "orders_today": orders_today,
                "completed_today": completed_today,
                "income_today": round(income, 2),
            }
        except Exception:
            return {"orders_today": 0, "completed_today": 0, "income_today": 0}

    def set_status(self, playerok_id: str, status: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                'UPDATE orders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?',
                (status, playerok_id),
            )
            conn.commit()
            conn.close()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ Ошибка смены статуса: {e}")
            return False

    def cancel_order(self, playerok_id: str) -> bool:
        return self.set_status(playerok_id, "cancelled")

    def delete_order(self, playerok_id: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute('DELETE FROM chats WHERE playerok_order_id = ?', (playerok_id,))
            cursor.execute('DELETE FROM orders WHERE playerok_order_id = ?', (playerok_id,))
            conn.commit()
            deleted = cursor.rowcount > 0
            conn.close()
            return deleted
        except Exception as e:
            print(f"❌ Ошибка удаления заказа: {e}")
            return False

    def get_completed_boost_orders(self, limit: int = 50) -> List[Dict[str, Any]]:
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE status = 'completed' AND order_type = 'boost'
                   AND vexboost_order_id IS NOT NULL
                   ORDER BY updated_at DESC LIMIT ?""",
                (limit,),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return []

    def record_id_reply(self, playerok_id: str, msg_id: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET last_id_msg_id = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE playerok_order_id = ?""",
                (msg_id, playerok_id),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка записи id reply: {e}")
            return False

    def get_orders_with_chats(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Заказы накрутки для обработки команд покупателя (id, refill)."""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE order_type = 'boost' AND status != 'cancelled'
                   ORDER BY updated_at DESC LIMIT ?""",
                (limit,),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return []

    def record_refill(self, playerok_id: str, msg_id: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders
                   SET last_refill_msg_id = ?, refill_count = COALESCE(refill_count, 0) + 1,
                       updated_at = CURRENT_TIMESTAMP
                   WHERE playerok_order_id = ?""",
                (msg_id, playerok_id),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка записи refill: {e}")
            return False

    def get_active_orders(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Заказы в очереди (pending + in_progress)"""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE status IN ('pending', 'in_progress')
                   ORDER BY created_at DESC LIMIT ?""",
                (limit,),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return []

    @staticmethod
    def _parse_price(price: Any) -> float:
        try:
            num = re.sub(r"[^\d.,]", "", str(price or "0")).replace(",", ".")
            if not num:
                return 0.0
            return float(num)
        except ValueError:
            return 0.0

    def get_combo_services(self, order: Dict[str, Any]) -> List[Dict[str, Any]]:
        raw = order.get("combo_services")
        if not raw:
            return []
        if isinstance(raw, list):
            return raw
        try:
            return json.loads(raw) if raw else []
        except (json.JSONDecodeError, TypeError):
            return []

    def update_combo_services(self, playerok_id: str, services: List[Dict[str, Any]]) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET combo_services = ?, updated_at = CURRENT_TIMESTAMP
                   WHERE playerok_order_id = ?""",
                (json.dumps(services, ensure_ascii=False), playerok_id),
            )
            conn.commit()
            conn.close()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ Ошибка combo_services: {e}")
            return False

    def get_orders_for_review_check(self, limit: int = 30) -> List[Dict[str, Any]]:
        """Завершённые заказы без благодарности за отзыв."""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE status = 'completed' AND review_thanked_at IS NULL
                   ORDER BY updated_at DESC LIMIT ?""",
                (limit,),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка review check: {e}")
            return []

    def record_review(self, playerok_id: str, rating: int, text: str = "") -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET review_rating = ?, review_text = ?,
                   updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?""",
                (rating, text or "", playerok_id),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка record_review: {e}")
            return False

    def mark_review_thanked(self, playerok_id: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET review_thanked_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?""",
                (playerok_id,),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка mark_review_thanked: {e}")
            return False

    def get_orders_for_refill_reminder(
        self, days_after: int = 7, max_reminders: int = 2, limit: int = 20
    ) -> List[Dict[str, Any]]:
        """Накрутка: завершённые заказы для напоминания о дозаказе."""
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE status = 'completed' AND order_type = 'boost'
                   AND vexboost_order_id IS NOT NULL
                   AND COALESCE(refill_reminder_count, 0) < ?
                   AND datetime(updated_at, '+' || ? || ' days') <= datetime('now', 'localtime')
                   AND (last_refill_reminder_at IS NULL
                        OR datetime(last_refill_reminder_at, '+' || ? || ' days') <= datetime('now', 'localtime'))
                   ORDER BY updated_at ASC LIMIT ?""",
                (max_reminders, days_after, days_after, limit),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка refill reminder: {e}")
            return []

    def record_refill_reminder(self, playerok_id: str) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET last_refill_reminder_at = CURRENT_TIMESTAMP,
                   refill_reminder_count = COALESCE(refill_reminder_count, 0) + 1,
                   updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?""",
                (playerok_id,),
            )
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка record_refill_reminder: {e}")
            return False

    def get_income_stats(self) -> Dict[str, Any]:
        """Доход и статистика за всё время и периоды."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            def _sum_completed(where: str = "", params: tuple = ()) -> float:
                cursor.execute(
                    f"SELECT price FROM orders WHERE status = 'completed' {where}",
                    params,
                )
                return round(sum(self._parse_price(p) for (p,) in cursor.fetchall()), 2)

            cursor.execute("SELECT COUNT(*) FROM orders WHERE status = 'completed'")
            completed_total = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM orders WHERE status = 'completed' AND order_type = 'boost'"
            )
            boost_completed = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM orders WHERE review_rating IS NOT NULL"
            )
            reviews_total = cursor.fetchone()[0]
            cursor.execute(
                "SELECT COUNT(*) FROM orders WHERE review_rating >= 5"
            )
            reviews_5star = cursor.fetchone()[0]
            cursor.execute("SELECT AVG(review_rating) FROM orders WHERE review_rating IS NOT NULL")
            avg_rating_row = cursor.fetchone()
            avg_rating = round(avg_rating_row[0], 2) if avg_rating_row[0] else 0

            income_all = _sum_completed()
            income_today = _sum_completed(
                "AND date(updated_at) = date('now', 'localtime')"
            )
            income_week = _sum_completed(
                "AND date(updated_at) >= date('now', '-7 days', 'localtime')"
            )
            income_month = _sum_completed(
                "AND date(updated_at) >= date('now', '-30 days', 'localtime')"
            )

            cursor.execute(
                """SELECT date(updated_at) as d, COUNT(*), SUM(0) FROM orders
                   WHERE status = 'completed'
                   AND date(updated_at) >= date('now', '-30 days', 'localtime')
                   GROUP BY date(updated_at) ORDER BY d"""
            )
            daily_rows = cursor.fetchall()
            daily = []
            for d, cnt, _ in daily_rows:
                cursor.execute(
                    "SELECT price FROM orders WHERE status='completed' AND date(updated_at)=?",
                    (d,),
                )
                day_income = round(
                    sum(self._parse_price(p) for (p,) in cursor.fetchall()), 2
                )
                daily.append({"date": d, "orders": cnt, "income": day_income})

            conn.close()
            return {
                "income_all": income_all,
                "income_today": income_today,
                "income_week": income_week,
                "income_month": income_month,
                "completed_total": completed_total,
                "boost_completed": boost_completed,
                "reviews_total": reviews_total,
                "reviews_5star": reviews_5star,
                "avg_rating": avg_rating,
                "daily": daily,
                **self.get_profit_stats(),
            }
        except Exception:
            return {
                "income_all": 0, "income_today": 0, "income_week": 0, "income_month": 0,
                "completed_total": 0, "boost_completed": 0, "reviews_total": 0,
                "reviews_5star": 0, "avg_rating": 0, "daily": [],
                "profit_all": 0, "profit_today": 0, "profit_week": 0, "profit_month": 0,
            }

    def record_relist_fee(
        self, playerok_id: str, premium_fee: float, relist_mode: str
    ) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET premium_fee = ?, relist_mode = ?,
                   updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?""",
                (premium_fee, relist_mode, playerok_id),
            )
            conn.commit()
            conn.close()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ Ошибка record_relist_fee: {e}")
            return False

    def record_profit(self, playerok_id: str, breakdown: Dict[str, Any]) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                """UPDATE orders SET
                   sale_price = ?, sale_commission = ?, premium_fee = ?,
                   withdrawal_fee = ?, vexboost_cost = ?, net_profit = ?,
                   relist_mode = ?, profit_calculated_at = CURRENT_TIMESTAMP,
                   updated_at = CURRENT_TIMESTAMP
                   WHERE playerok_order_id = ?""",
                (
                    breakdown.get("sale_price"),
                    breakdown.get("sale_commission"),
                    breakdown.get("premium_fee"),
                    breakdown.get("withdrawal_fee"),
                    breakdown.get("vexboost_cost"),
                    breakdown.get("net_profit"),
                    breakdown.get("relist_mode"),
                    playerok_id,
                ),
            )
            conn.commit()
            conn.close()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ Ошибка record_profit: {e}")
            return False

    def get_profit_stats(self) -> Dict[str, Any]:
        """Суммарная чистая прибыль по завершённым заказам накрутки."""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()

            def _sum(where: str = "", params: tuple = ()) -> float:
                cursor.execute(
                    f"""SELECT COALESCE(SUM(net_profit), 0) FROM orders
                        WHERE status = 'completed' AND order_type = 'boost'
                        AND net_profit IS NOT NULL {where}""",
                    params,
                )
                row = cursor.fetchone()
                return round(float(row[0] or 0), 2)

            profit_all = _sum()
            profit_today = _sum("AND date(profit_calculated_at) = date('now', 'localtime')")
            profit_week = _sum(
                "AND date(profit_calculated_at) >= date('now', '-7 days', 'localtime')"
            )
            profit_month = _sum(
                "AND date(profit_calculated_at) >= date('now', '-30 days', 'localtime')"
            )
            conn.close()
            return {
                "profit_all": profit_all,
                "profit_today": profit_today,
                "profit_week": profit_week,
                "profit_month": profit_month,
            }
        except Exception:
            return {
                "profit_all": 0,
                "profit_today": 0,
                "profit_week": 0,
                "profit_month": 0,
            }

    def mark_completed(self, playerok_id: str) -> bool:
        """Отметить заказ как выполненный"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute('''
                UPDATE orders 
                SET status = ?, completed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                WHERE playerok_order_id = ?
            ''', ('completed', playerok_id))
            
            conn.commit()
            conn.close()
            print(f"✅ Заказ #{playerok_id} отмечен как выполненный")
            return True
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return False
    
    def add_chat_message(self, playerok_id: str, message: str) -> bool:
        """Добавить сообщение в чат заказа"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # Получаем существующие сообщения
            cursor.execute('SELECT messages FROM chats WHERE playerok_order_id = ?', (playerok_id,))
            row = cursor.fetchone()
            
            messages = []
            if row and row[0]:
                messages = json.loads(row[0])
            
            # Добавляем новое сообщение
            messages.append({
                'timestamp': datetime.now().isoformat(),
                'text': message
            })
            
            # Сохраняем
            if row:
                cursor.execute('''
                    UPDATE chats 
                    SET messages = ?, last_update = CURRENT_TIMESTAMP
                    WHERE playerok_order_id = ?
                ''', (json.dumps(messages), playerok_id))
            else:
                cursor.execute('''
                    INSERT INTO chats (playerok_order_id, messages)
                    VALUES (?, ?)
                ''', (playerok_id, json.dumps(messages)))
            
            conn.commit()
            conn.close()
            return True
        except Exception as e:
            print(f"❌ Ошибка добавления сообщения: {e}")
            return False

    def set_relist_pending(self, playerok_id: str, pending: bool = True) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE orders SET relist_pending = ?, updated_at = CURRENT_TIMESTAMP WHERE playerok_order_id = ?",
                (1 if pending else 0, playerok_id),
            )
            conn.commit()
            conn.close()
            return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ Ошибка relist_pending: {e}")
            return False

    def get_relist_pending_orders(self, limit: int = 20) -> List[Dict[str, Any]]:
        try:
            conn = sqlite3.connect(self.db_path)
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()
            cursor.execute(
                """SELECT * FROM orders
                   WHERE relist_pending = 1
                   ORDER BY updated_at DESC LIMIT ?""",
                (limit,),
            )
            rows = cursor.fetchall()
            conn.close()
            return [dict(row) for row in rows]
        except Exception as e:
            print(f"❌ Ошибка: {e}")
            return []
