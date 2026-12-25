from datetime import datetime, timezone
import aiosqlite
from bot.config import config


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
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id)
                )
                """
            )
            await self._ensure_column(conn, "users", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await self._ensure_column(conn, "users", "promo_rank", "INTEGER")
            await self._ensure_column(conn, "transactions", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await conn.commit()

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
                    INSERT INTO transactions (tx_hash, user_id, network, amount_usdt, bonus_usdt, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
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

    async def get_stats(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute("SELECT COUNT(*) FROM users") as c1:
                total_users = (await c1.fetchone())[0]
            async with conn.execute(
                "SELECT COUNT(*) FROM users WHERE card_status = 'paid'"
            ) as c2:
                paid_cards = (await c2.fetchone())[0]
            async with conn.execute(
                "SELECT COALESCE(SUM(amount_usdt), 0), COALESCE(SUM(bonus_usdt), 0) FROM transactions"
            ) as c3:
                row = await c3.fetchone()
                total_usdt, total_bonus = row[0], row[1]

        return {
            "total_users": total_users,
            "paid_cards": paid_cards,
            "total_usdt": round(float(total_usdt), 2),
            "total_bonus": round(float(total_bonus), 2),
        }


db = Database(config.db_path)