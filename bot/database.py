from datetime import datetime, timezone
import aiosqlite
from bot.config import config
from bot.services.sim_catalog import build_sim_catalog


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _connect(self):
        return aiosqlite.connect(self.db_path, timeout=15)

    async def _ensure_column(
        self,
        conn: aiosqlite.Connection,
        table: str,
        column: str,
        definition: str,
    ) -> None:
        async with conn.execute(f"PRAGMA table_info({table})") as cursor:
            existing_cols = {row[1] for row in await cursor.fetchall()}
        if column not in existing_cols:
            await conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    async def init(self) -> None:
        async with self._connect() as conn:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA foreign_keys=ON;")
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_members (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    first_seen_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    full_name TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    national_id TEXT NOT NULL,
                    address TEXT NOT NULL,
                    postal_code TEXT,
                    doto_usdt_balance REAL NOT NULL DEFAULT 0.0,
                    bonus_usdt REAL NOT NULL DEFAULT 0.0,
                    card_status TEXT NOT NULL DEFAULT 'none',
                    promo_rank INTEGER,
                    created_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tx_hash TEXT NOT NULL UNIQUE,
                    user_id INTEGER NOT NULL,
                    network TEXT NOT NULL,
                    amount_usdt REAL NOT NULL,
                    bonus_usdt REAL NOT NULL DEFAULT 0.0,
                    product_type TEXT NOT NULL DEFAULT 'card',
                    product_detail TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sim_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    phone_number TEXT NOT NULL UNIQUE,
                    suffix TEXT NOT NULL UNIQUE,
                    category TEXT NOT NULL,
                    tier_label TEXT NOT NULL,
                    price_usdt REAL NOT NULL,
                    rond_score INTEGER NOT NULL DEFAULT 50,
                    status TEXT NOT NULL DEFAULT 'available',
                    buyer_user_id INTEGER,
                    sold_tx_hash TEXT,
                    sold_at TEXT
                )
                """
            )
            await self._ensure_column(conn, "users", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await self._ensure_column(conn, "users", "promo_rank", "INTEGER")
            await self._ensure_column(conn, "transactions", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await self._ensure_column(conn, "transactions", "product_type", "TEXT NOT NULL DEFAULT 'card'")
            await self._ensure_column(conn, "transactions", "product_detail", "TEXT")
            await self._ensure_column(conn, "sim_cards", "rond_score", "INTEGER NOT NULL DEFAULT 50")

            # همگام‌سازی کاتالوگ ۲۰۰ شماره (فقط شماره‌های موجود آپدیت می‌شوند و شماره‌های فروخته‌شده دست‌نخورده می‌مانند)
            catalog = build_sim_catalog()
            await conn.executemany(
                """
                INSERT INTO sim_cards (phone_number, suffix, category, tier_label, price_usdt, rond_score)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(phone_number) DO UPDATE SET
                    category = excluded.category,
                    tier_label = excluded.tier_label,
                    price_usdt = excluded.price_usdt,
                    rond_score = excluded.rond_score
                WHERE sim_cards.status = 'available'
                """,
                [
                    (
                        item["phone_number"],
                        item["suffix"],
                        item["category"],
                        item["tier_label"],
                        item["price_usdt"],
                        item["rond_score"],
                    )
                    for item in catalog
                ],
            )
            await conn.commit()

    async def get_setting(self, key: str) -> str | None:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT value FROM bot_settings WHERE key = ?", (key,)
            ) as cursor:
                row = await cursor.fetchone()
                return str(row[0]) if row else None

    async def set_setting(self, key: str, value: str) -> None:
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO bot_settings (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            await conn.commit()

    async def touch_member(
        self,
        user_id: int,
        username: str | None,
        full_name: str | None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO bot_members (user_id, username, full_name, first_seen_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = excluded.full_name,
                    last_seen_at = excluded.last_seen_at
                """,
                (user_id, username, full_name or "", now, now),
            )
            await conn.commit()

    async def get_all_member_ids(self) -> list[int]:
        async with self._connect() as conn:
            async with conn.execute(
                """
                SELECT user_id FROM bot_members
                UNION
                SELECT user_id FROM users
                """
            ) as cursor:
                return [int(row[0]) for row in await cursor.fetchall()]

    async def get_user(self, user_id: int) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM users WHERE user_id = ?", (user_id,)
            ) as cursor:
                row = await cursor.fetchone()
                return dict(row) if row else None

    async def is_national_id_taken(self, national_id: str, exclude_user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM users WHERE national_id = ? AND user_id != ?",
                (national_id, exclude_user_id),
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def upsert_user(
        self,
        user_id: int,
        username: str | None,
        full_name: str,
        phone: str,
        national_id: str,
        address: str,
        postal_code: str | None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT INTO users (
                    user_id, username, full_name, phone, national_id,
                    address, postal_code, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = excluded.full_name,
                    phone = excluded.phone,
                    national_id = excluded.national_id,
                    address = excluded.address,
                    postal_code = excluded.postal_code
                """,
                (user_id, username, full_name, phone, national_id, address, postal_code, now),
            )
            await conn.commit()

    async def is_tx_used(self, tx_hash: str) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM transactions WHERE tx_hash = ?", (tx_hash.lower(),)
            ) as cursor:
                return (await cursor.fetchone()) is not None

    async def get_promo_status(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(promo_rank), 0) FROM users WHERE card_status = 'paid'"
            ) as cur:
                paid_count, max_rank = await cur.fetchone()

        claimed = max(config.promo_base_count + paid_count, max_rank)
        total = config.promo_total_slots
        remaining = max(0, total - claimed)
        next_rank = claimed + 1

        return {
            "claimed": claimed,
            "total": total,
            "remaining": remaining,
            "next_rank": next_rank,
            "is_open": next_rank <= total,
        }

    async def record_verified_payment(
        self,
        user_id: int,
        username: str | None,
        tx_hash: str,
        network: str,
        amount_usdt: float,
        bonus_usdt: float = 0.0,
    ) -> dict | None:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            try:
                await conn.execute("PRAGMA foreign_keys=ON;")
                await conn.execute("BEGIN IMMEDIATE")

                async with conn.execute(
                    "SELECT promo_rank FROM users WHERE user_id = ?", (user_id,)
                ) as cur:
                    user_row = await cur.fetchone()
                    if not user_row:
                        await conn.rollback()
                        return None
                    current_rank = user_row[0]

                if current_rank is None:
                    async with conn.execute(
                        """
                        SELECT COUNT(*), COALESCE(MAX(promo_rank), 0)
                        FROM users
                        WHERE card_status = 'paid' AND user_id != ?
                        """,
                        (user_id,),
                    ) as cur:
                        paid_others, max_rank = await cur.fetchone()
                    assigned_rank = max(
                        config.promo_base_count + paid_others + 1,
                        max_rank + 1,
                    )
                else:
                    assigned_rank = current_rank

                await conn.execute(
                    """
                    INSERT INTO transactions (
                        tx_hash, user_id, network, amount_usdt, bonus_usdt, product_type, product_detail, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'card', 'DotOne Pay Card', ?)
                    """,
                    (tx_hash.lower(), user_id, network, amount_usdt, bonus_usdt, now),
                )
                await conn.execute(
                    """
                    UPDATE users
                    SET username = ?,
                        doto_usdt_balance = doto_usdt_balance + ?,
                        bonus_usdt = bonus_usdt + ?,
                        card_status = 'paid',
                        promo_rank = ?
                    WHERE user_id = ?
                    """,
                    (username, amount_usdt, bonus_usdt, assigned_rank, user_id),
                )

                async with conn.execute(
                    """
                    SELECT COUNT(*), COALESCE(SUM(amount_usdt), 0), COALESCE(SUM(bonus_usdt), 0)
                    FROM transactions
                    WHERE user_id = ?
                    """,
                    (user_id,),
                ) as cur:
                    tx_count, total_spent, total_bonus = await cur.fetchone()

                await conn.commit()
                return {
                    "promo_rank": assigned_rank,
                    "tx_count": int(tx_count),
                    "total_spent": round(float(total_spent), 2),
                    "total_bonus": round(float(total_bonus), 2),
                }
            except aiosqlite.IntegrityError:
                await conn.rollback()
                return None

    # --- متدهای فروشگاه سیم‌کارت ---

    async def get_sim_available_counts(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute(
                """
                SELECT category, COUNT(*)
                FROM sim_cards
                WHERE status = 'available'
                GROUP BY category
                """
            ) as cursor:
                rows = dict(await cursor.fetchall())
        return {
            "rond": int(rows.get("rond", 0)),
            "normal": int(rows.get("normal", 0)),
        }

    async def get_sim_page(
        self,
        category: str,
        page: int,
        page_size: int = 10,
        sort_by: str = "rond",
    ) -> tuple[list[dict], int]:
        sort_map = {
            "rond": "rond_score DESC, price_usdt DESC, id ASC",
            "price_asc": "price_usdt ASC, rond_score DESC, id ASC",
            "price_desc": "price_usdt DESC, rond_score DESC, id ASC",
        }
        order_sql = sort_map.get(sort_by, sort_map["rond"])
        offset = max(0, (page - 1) * page_size)

        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT COUNT(*) FROM sim_cards WHERE category = ? AND status = 'available'",
                (category,),
            ) as c_cur:
                total = int((await c_cur.fetchone())[0])

            async with conn.execute(
                f"""
                SELECT * FROM sim_cards
                WHERE category = ? AND status = 'available'
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                (category, page_size, offset),
            ) as cur:
                items = [dict(r) for r in await cur.fetchall()]

        return items, total

    async def search_available_sims(self, digits: str, limit: int = 10) -> list[dict]:
        pattern = f"%{digits}%"
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                """
                SELECT * FROM sim_cards
                WHERE status = 'available' AND suffix LIKE ?
                ORDER BY rond_score DESC, price_usdt DESC
                LIMIT ?
                """,
                (pattern, limit),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def get_sim_by_id(self, sim_id: int) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM sim_cards WHERE id = ?", (sim_id,)
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_user_sims(self, user_id: int) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                """
                SELECT phone_number, category, tier_label, price_usdt, sold_at
                FROM sim_cards
                WHERE buyer_user_id = ? AND status = 'sold'
                ORDER BY sold_at DESC
                """,
                (user_id,),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def record_verified_sim_payment(
        self,
        user_id: int,
        username: str | None,
        sim_id: int,
        tx_hash: str,
        network: str,
        amount_usdt: float,
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            try:
                await conn.execute("PRAGMA foreign_keys=ON;")
                await conn.execute("BEGIN IMMEDIATE")

                async with conn.execute(
                    "SELECT phone_number, status FROM sim_cards WHERE id = ?", (sim_id,)
                ) as cur:
                    sim_row = await cur.fetchone()
                    if not sim_row or sim_row[1] != "available":
                        await conn.rollback()
                        return {"ok": False, "reason": "already_sold"}
                    phone_number = sim_row[0]

                async with conn.execute(
                    "SELECT 1 FROM users WHERE user_id = ?", (user_id,)
                ) as cur:
                    if not await cur.fetchone():
                        await conn.rollback()
                        return {"ok": False, "reason": "no_user"}

                await conn.execute(
                    """
                    INSERT INTO transactions (
                        tx_hash, user_id, network, amount_usdt, bonus_usdt, product_type, product_detail, created_at
                    )
                    VALUES (?, ?, ?, ?, 0.0, 'sim', ?, ?)
                    """,
                    (tx_hash.lower(), user_id, network, amount_usdt, phone_number, now),
                )
                await conn.execute(
                    """
                    UPDATE sim_cards
                    SET status = 'sold',
                        buyer_user_id = ?,
                        sold_tx_hash = ?,
                        sold_at = ?
                    WHERE id = ? AND status = 'available'
                    """,
                    (user_id, tx_hash.lower(), now, sim_id),
                )
                await conn.execute(
                    "UPDATE users SET username = ? WHERE user_id = ?",
                    (username, user_id),
                )

                async with conn.execute(
                    """
                    SELECT COUNT(*), COALESCE(SUM(amount_usdt), 0)
                    FROM transactions
                    WHERE user_id = ?
                    """,
                    (user_id,),
                ) as cur:
                    tx_count, total_spent = await cur.fetchone()

                await conn.commit()
                return {
                    "ok": True,
                    "tx_count": int(tx_count),
                    "total_spent": round(float(total_spent), 2),
                }
            except aiosqlite.IntegrityError:
                await conn.rollback()
                return {"ok": False, "reason": "duplicate_tx"}

    async def get_stats(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT COUNT(*) FROM (SELECT user_id FROM bot_members UNION SELECT user_id FROM users)"
            ) as c0:
                total_members = (await c0.fetchone())[0]
            async with conn.execute("SELECT COUNT(*) FROM users") as c1:
                total_users = (await c1.fetchone())[0]
            async with conn.execute(
                "SELECT COUNT(*) FROM users WHERE card_status = 'paid'"
            ) as c2:
                paid_cards = (await c2.fetchone())[0]
            async with conn.execute(
                "SELECT COUNT(*) FROM sim_cards WHERE status = 'sold'"
            ) as c_sim:
                sold_sims = (await c_sim.fetchone())[0]
            async with conn.execute(
                "SELECT COALESCE(SUM(amount_usdt), 0), COALESCE(SUM(bonus_usdt), 0) FROM transactions"
            ) as c3:
                row = await c3.fetchone()
                total_usdt, total_bonus = row[0], row[1]

        return {
            "total_members": int(total_members),
            "total_users": int(total_users),
            "paid_cards": int(paid_cards),
            "sold_sims": int(sold_sims),
            "total_usdt": round(float(total_usdt), 2),
            "total_bonus": round(float(total_bonus), 2),
        }


db = Database(config.db_path)