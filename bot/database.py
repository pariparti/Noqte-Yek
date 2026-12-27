from datetime import datetime, timezone
import uuid
import aiosqlite

from bot.config import config
from bot.services.hd_wallet import derive_user_address
from bot.services.sim_catalog import build_sim_catalog


class Database:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _connect(self):
        return aiosqlite.connect(self.db_path, timeout=20)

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
                    usd_balance_micro INTEGER NOT NULL DEFAULT 0,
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

            # چهار جدول سیستم واریز و تجمیع BSC (ذخیره اعداد به صورت صحیح دقیق بدون float)
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS wallets (
                    user_id INTEGER PRIMARY KEY,
                    address TEXT NOT NULL UNIQUE,
                    derivation_index INTEGER NOT NULL UNIQUE,
                    last_tx_id TEXT,
                    last_tx_timestamp INTEGER,
                    last_scanned_block INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deposits (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    token TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    amount_usd_micro INTEGER NOT NULL,
                    txid TEXT NOT NULL,
                    log_index INTEGER NOT NULL,
                    block_number INTEGER NOT NULL,
                    tx_timestamp INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(txid, log_index)
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS internal_transfers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sweep_id INTEGER,
                    type TEXT NOT NULL,
                    from_address TEXT NOT NULL,
                    to_address TEXT NOT NULL,
                    amount TEXT NOT NULL,
                    txid TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sweeps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    current_step TEXT NOT NULL DEFAULT 'topup_gas',
                    status TEXT NOT NULL DEFAULT 'pending',
                    retries INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

            await self._ensure_column(conn, "users", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await self._ensure_column(conn, "users", "promo_rank", "INTEGER")
            await self._ensure_column(conn, "users", "usd_balance_micro", "INTEGER NOT NULL DEFAULT 0")
            await self._ensure_column(conn, "transactions", "bonus_usdt", "REAL NOT NULL DEFAULT 0.0")
            await self._ensure_column(conn, "transactions", "product_type", "TEXT NOT NULL DEFAULT 'card'")
            await self._ensure_column(conn, "transactions", "product_detail", "TEXT")
            await self._ensure_column(conn, "sim_cards", "rond_score", "INTEGER NOT NULL DEFAULT 50")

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

    # --- کیف پول، واریز و تجمیع ---

    async def get_or_create_wallet(self, user_id: int, hd_seed: str, initial_block: int = 0) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute("SELECT * FROM wallets WHERE user_id = ?", (user_id,)) as cur:
                    existing = await cur.fetchone()
                    if existing:
                        await conn.commit()
                        return dict(existing)

                async with conn.execute("SELECT COALESCE(MAX(derivation_index), -1) FROM wallets") as cur:
                    max_idx = int((await cur.fetchone())[0])

                next_idx = max_idx + 1
                address = derive_user_address(hd_seed, next_idx)
                start_block = max(0, int(initial_block))

                await conn.execute(
                    """
                    INSERT INTO wallets (user_id, address, derivation_index, last_scanned_block, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (user_id, address, next_idx, start_block, now),
                )
                async with conn.execute("SELECT * FROM wallets WHERE user_id = ?", (user_id,)) as cur:
                    created = await cur.fetchone()
                await conn.commit()
                return dict(created)
            except Exception:
                await conn.rollback()
                raise

    async def get_wallet(self, user_id: int) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM wallets WHERE user_id = ?", (user_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def update_wallet_scanned_block(self, user_id: int, new_scanned_block: int) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "UPDATE wallets SET last_scanned_block = MAX(last_scanned_block, ?) WHERE user_id = ?",
                (max(0, int(new_scanned_block)), user_id),
            )
            await conn.commit()

    async def is_internal_tx(self, txid: str) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM internal_transfers WHERE txid = ?", (txid.lower(),)
            ) as cur:
                return (await cur.fetchone()) is not None

    async def credit_deposit_atomic(
        self,
        user_id: int,
        token: str,
        amount_wei: int,
        amount_usd_micro: int,
        txid: str,
        log_index: int,
        block_number: int,
        tx_timestamp: int,
    ) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        txid_norm = txid.lower()
        async with self._connect() as conn:
            try:
                await conn.execute("BEGIN IMMEDIATE")

                async with conn.execute(
                    "SELECT 1 FROM internal_transfers WHERE txid = ?", (txid_norm,)
                ) as cur:
                    if await cur.fetchone():
                        await conn.rollback()
                        return False

                await conn.execute(
                    """
                    INSERT INTO deposits (
                        user_id, token, amount, amount_usd_micro, txid,
                        log_index, block_number, tx_timestamp, status, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'credited', ?)
                    """,
                    (
                        user_id,
                        token,
                        str(int(amount_wei)),
                        int(amount_usd_micro),
                        txid_norm,
                        int(log_index),
                        int(block_number),
                        int(tx_timestamp),
                        now,
                    ),
                )

                await conn.execute(
                    "UPDATE users SET usd_balance_micro = usd_balance_micro + ? WHERE user_id = ?",
                    (int(amount_usd_micro), user_id),
                )

                await conn.execute(
                    """
                    UPDATE wallets
                    SET last_tx_id = ?,
                        last_tx_timestamp = MAX(COALESCE(last_tx_timestamp, 0), ?)
                    WHERE user_id = ?
                    """,
                    (txid_norm, int(tx_timestamp), user_id),
                )

                async with conn.execute(
                    "SELECT id FROM sweeps WHERE user_id = ? AND status IN ('pending', 'in_progress') LIMIT 1",
                    (user_id,),
                ) as cur:
                    active_sweep = await cur.fetchone()

                if not active_sweep:
                    await conn.execute(
                        """
                        INSERT INTO sweeps (user_id, current_step, status, retries, created_at, updated_at)
                        VALUES (?, 'topup_gas', 'pending', 0, ?, ?)
                        """,
                        (user_id, now, now),
                    )

                await conn.commit()
                return True
            except aiosqlite.IntegrityError:
                await conn.rollback()
                return False

    async def get_user_usd_balance_micro(self, user_id: int) -> int:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT usd_balance_micro FROM users WHERE user_id = ?", (user_id,)
            ) as cur:
                row = await cur.fetchone()
                if row is not None:
                    return int(row[0] or 0)
            async with conn.execute(
                "SELECT COALESCE(SUM(amount_usd_micro), 0) FROM deposits WHERE user_id = ? AND status = 'credited'",
                (user_id,),
            ) as cur:
                return int((await cur.fetchone())[0] or 0)

    async def get_user_deposits(self, user_id: int, limit: int = 10) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM deposits WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limit)
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def get_recent_deposits(self, limit: int = 10) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM deposits ORDER BY id DESC LIMIT ?", (limit,)) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def record_internal_transfer(
        self,
        sweep_id: int,
        transfer_type: str,
        from_address: str,
        to_address: str,
        amount_wei: int,
        txid: str,
        status: str = "broadcasting",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            await conn.execute(
                """
                INSERT OR IGNORE INTO internal_transfers (
                    sweep_id, type, from_address, to_address, amount, txid, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sweep_id, transfer_type, from_address, to_address, str(int(amount_wei)), txid.lower(), status, now),
            )
            await conn.commit()

    async def update_internal_transfer_status(self, txid: str, status: str) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "UPDATE internal_transfers SET status = ? WHERE txid = ?", (status, txid.lower())
            )
            await conn.commit()

    async def get_pending_internal_transfer(self, sweep_id: int, transfer_type: str) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                """
                SELECT * FROM internal_transfers
                WHERE sweep_id = ? AND type = ? AND status IN ('broadcasting', 'pending')
                ORDER BY id DESC LIMIT 1
                """,
                (sweep_id, transfer_type),
            ) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_actionable_sweeps(self, max_retries: int = 5) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM sweeps WHERE status IN ('pending', 'in_progress') AND retries < ? ORDER BY id ASC",
                (max_retries,),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def update_sweep(
        self,
        sweep_id: int,
        current_step: str | None = None,
        status: str | None = None,
        retries: int | None = None,
        last_error: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        sets = ["updated_at = ?"]
        vals: list = [now]
        if current_step is not None:
            sets.append("current_step = ?")
            vals.append(current_step)
        if status is not None:
            sets.append("status = ?")
            vals.append(status)
        if retries is not None:
            sets.append("retries = ?")
            vals.append(retries)
        if last_error is not None:
            sets.append("last_error = ?")
            vals.append(last_error[:500])
        vals.append(sweep_id)
        async with self._connect() as conn:
            await conn.execute(f"UPDATE sweeps SET {', '.join(sets)} WHERE id = ?", vals)
            await conn.commit()

    async def get_sweeps_summary(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute("SELECT status, COUNT(*) FROM sweeps GROUP BY status") as cur:
                counts = dict(await cur.fetchall())
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM sweeps WHERE status IN ('failed', 'pending', 'in_progress') ORDER BY id DESC LIMIT 8"
            ) as cur:
                recent = [dict(r) for r in await cur.fetchall()]
        return {
            "pending": int(counts.get("pending", 0)),
            "in_progress": int(counts.get("in_progress", 0)),
            "completed": int(counts.get("completed", 0)),
            "failed": int(counts.get("failed", 0)),
            "recent": recent,
        }

    async def retry_failed_sweeps(self) -> int:
        now = datetime.now(timezone.utc).isoformat()
        async with self._connect() as conn:
            cur = await conn.execute(
                "UPDATE sweeps SET status = 'pending', retries = 0, last_error = NULL, updated_at = ? WHERE status = 'failed'",
                (now,),
            )
            await conn.commit()
            return cur.rowcount

    # --- خرید اتمیک کارت و سیم‌کارت از موجودی کیف پول دلاری ---

    async def purchase_card_from_balance(
        self,
        user_id: int,
        username: str | None,
        spend_usd_micro: int,
        bonus_usd_micro: int,
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        order_ref = f"CARD-{uuid.uuid4().hex[:12].upper()}"
        spend_usd = round(spend_usd_micro / 1_000_000, 2)
        bonus_usd = round(bonus_usd_micro / 1_000_000, 2)

        async with self._connect() as conn:
            await conn.execute("PRAGMA foreign_keys=ON;")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute(
                    "SELECT usd_balance_micro, promo_rank FROM users WHERE user_id = ?", (user_id,)
                ) as cur:
                    row = await cur.fetchone()
                    if not row:
                        await conn.rollback()
                        return {"ok": False, "reason": "no_user"}
                    bal_micro, current_rank = int(row[0] or 0), row[1]

                if bal_micro < spend_usd_micro:
                    await conn.rollback()
                    return {"ok": False, "reason": "insufficient_balance", "balance_micro": bal_micro}

                if current_rank is None:
                    async with conn.execute(
                        "SELECT COUNT(*), COALESCE(MAX(promo_rank), 0) FROM users WHERE card_status = 'paid' AND user_id != ?",
                        (user_id,),
                    ) as cur:
                        paid_others, max_rank = await cur.fetchone()
                    assigned_rank = max(config.promo_base_count + paid_others + 1, max_rank + 1)
                else:
                    assigned_rank = int(current_rank)

                await conn.execute(
                    """
                    UPDATE users
                    SET username = ?,
                        usd_balance_micro = usd_balance_micro - ?,
                        doto_usdt_balance = doto_usdt_balance + ?,
                        bonus_usdt = bonus_usdt + ?,
                        card_status = 'paid',
                        promo_rank = ?
                    WHERE user_id = ?
                    """,
                    (username, int(spend_usd_micro), spend_usd, bonus_usd, assigned_rank, user_id),
                )
                await conn.execute(
                    """
                    INSERT INTO transactions (
                        tx_hash, user_id, network, amount_usdt, bonus_usdt, product_type, product_detail, created_at
                    )
                    VALUES (?, ?, 'WALLET_USD', ?, ?, 'card', 'DotOne Pay Card', ?)
                    """,
                    (order_ref, user_id, spend_usd, bonus_usd, now),
                )

                async with conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(amount_usdt), 0), COALESCE(SUM(bonus_usdt), 0) FROM transactions WHERE user_id = ?",
                    (user_id,),
                ) as cur:
                    tx_count, total_spent, total_bonus = await cur.fetchone()

                await conn.commit()
                return {
                    "ok": True,
                    "order_ref": order_ref,
                    "promo_rank": assigned_rank,
                    "new_balance_micro": bal_micro - spend_usd_micro,
                    "tx_count": int(tx_count),
                    "total_spent": round(float(total_spent), 2),
                    "total_bonus": round(float(total_bonus), 2),
                }
            except Exception:
                await conn.rollback()
                raise

    async def purchase_sim_from_balance(
        self,
        user_id: int,
        username: str | None,
        sim_id: int,
        price_usd_micro: int,
    ) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        order_ref = f"SIM-{uuid.uuid4().hex[:12].upper()}"
        price_usd = round(price_usd_micro / 1_000_000, 2)

        async with self._connect() as conn:
            await conn.execute("PRAGMA foreign_keys=ON;")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute(
                    "SELECT phone_number, status FROM sim_cards WHERE id = ?", (sim_id,)
                ) as cur:
                    sim_row = await cur.fetchone()
                    if not sim_row or sim_row[1] != "available":
                        await conn.rollback()
                        return {"ok": False, "reason": "already_sold"}
                    phone_number = sim_row[0]

                async with conn.execute(
                    "SELECT usd_balance_micro FROM users WHERE user_id = ?", (user_id,)
                ) as cur:
                    user_row = await cur.fetchone()
                    if not user_row:
                        await conn.rollback()
                        return {"ok": False, "reason": "no_user"}
                    bal_micro = int(user_row[0] or 0)

                if bal_micro < price_usd_micro:
                    await conn.rollback()
                    return {"ok": False, "reason": "insufficient_balance", "balance_micro": bal_micro}

                await conn.execute(
                    "UPDATE users SET username = ?, usd_balance_micro = usd_balance_micro - ? WHERE user_id = ?",
                    (username, int(price_usd_micro), user_id),
                )
                await conn.execute(
                    """
                    UPDATE sim_cards
                    SET status = 'sold', buyer_user_id = ?, sold_tx_hash = ?, sold_at = ?
                    WHERE id = ? AND status = 'available'
                    """,
                    (user_id, order_ref, now, sim_id),
                )
                await conn.execute(
                    """
                    INSERT INTO transactions (
                        tx_hash, user_id, network, amount_usdt, bonus_usdt, product_type, product_detail, created_at
                    )
                    VALUES (?, ?, 'WALLET_USD', ?, 0.0, 'sim', ?, ?)
                    """,
                    (order_ref, user_id, price_usd, phone_number, now),
                )

                async with conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(amount_usdt), 0) FROM transactions WHERE user_id = ?",
                    (user_id,),
                ) as cur:
                    tx_count, total_spent = await cur.fetchone()

                await conn.commit()
                return {
                    "ok": True,
                    "order_ref": order_ref,
                    "new_balance_micro": bal_micro - price_usd_micro,
                    "tx_count": int(tx_count),
                    "total_spent": round(float(total_spent), 2),
                }
            except Exception:
                await conn.rollback()
                raise

    # --- متدهای مشترک ربات ---

    async def get_setting(self, key: str) -> str | None:
        async with self._connect() as conn:
            async with conn.execute("SELECT value FROM bot_settings WHERE key = ?", (key,)) as cur:
                row = await cur.fetchone()
                return str(row[0]) if row else None

    async def set_setting(self, key: str, value: str) -> None:
        async with self._connect() as conn:
            await conn.execute(
                "INSERT INTO bot_settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            await conn.commit()

    async def touch_member(self, user_id: int, username: str | None, full_name: str | None) -> None:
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
            async with conn.execute("SELECT user_id FROM bot_members UNION SELECT user_id FROM users") as cur:
                return [int(row[0]) for row in await cur.fetchall()]

    async def get_user(self, user_id: int) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def is_national_id_taken(self, national_id: str, exclude_user_id: int) -> bool:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT 1 FROM users WHERE national_id = ? AND user_id != ?", (national_id, exclude_user_id)
            ) as cur:
                return (await cur.fetchone()) is not None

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
            async with conn.execute(
                "SELECT COALESCE(SUM(amount_usd_micro), 0) FROM deposits WHERE user_id = ? AND status = 'credited'",
                (user_id,),
            ) as cur:
                existing_dep_micro = int((await cur.fetchone())[0] or 0)

            await conn.execute(
                """
                INSERT INTO users (
                    user_id, username, full_name, phone, national_id,
                    address, postal_code, usd_balance_micro, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    full_name = excluded.full_name,
                    phone = excluded.phone,
                    national_id = excluded.national_id,
                    address = excluded.address,
                    postal_code = excluded.postal_code
                """,
                (user_id, username, full_name, phone, national_id, address, postal_code, existing_dep_micro, now),
            )
            await conn.commit()

    async def get_promo_status(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT COUNT(*), COALESCE(MAX(promo_rank), 0) FROM users WHERE card_status = 'paid'"
            ) as cur:
                paid_count, max_rank = await cur.fetchone()
        claimed = max(config.promo_base_count + paid_count, max_rank)
        total = config.promo_total_slots
        return {
            "claimed": claimed,
            "total": total,
            "remaining": max(0, total - claimed),
            "next_rank": claimed + 1,
            "is_open": (claimed + 1) <= total,
        }

    async def get_sim_available_counts(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute(
                "SELECT category, COUNT(*) FROM sim_cards WHERE status = 'available' GROUP BY category"
            ) as cur:
                rows = dict(await cur.fetchall())
        return {"rond": int(rows.get("rond", 0)), "normal": int(rows.get("normal", 0))}

    async def get_sim_page(self, category: str, page: int, page_size: int = 10, sort_by: str = "rond") -> tuple[list[dict], int]:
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
                "SELECT COUNT(*) FROM sim_cards WHERE category = ? AND status = 'available'", (category,)
            ) as c_cur:
                total = int((await c_cur.fetchone())[0])
            async with conn.execute(
                f"SELECT * FROM sim_cards WHERE category = ? AND status = 'available' ORDER BY {order_sql} LIMIT ? OFFSET ?",
                (category, page_size, offset),
            ) as cur:
                items = [dict(r) for r in await cur.fetchall()]
        return items, total

    async def search_available_sims(self, digits: str, limit: int = 10) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT * FROM sim_cards WHERE status = 'available' AND suffix LIKE ? ORDER BY rond_score DESC, price_usdt DESC LIMIT ?",
                (f"%{digits}%", limit),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def get_sim_by_id(self, sim_id: int) -> dict | None:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute("SELECT * FROM sim_cards WHERE id = ?", (sim_id,)) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def get_user_sims(self, user_id: int) -> list[dict]:
        async with self._connect() as conn:
            conn.row_factory = aiosqlite.Row
            async with conn.execute(
                "SELECT phone_number, category, tier_label, price_usdt, sold_at FROM sim_cards WHERE buyer_user_id = ? AND status = 'sold' ORDER BY sold_at DESC",
                (user_id,),
            ) as cur:
                return [dict(r) for r in await cur.fetchall()]

    async def get_stats(self) -> dict:
        async with self._connect() as conn:
            async with conn.execute("SELECT COUNT(*) FROM (SELECT user_id FROM bot_members UNION SELECT user_id FROM users)") as c0:
                total_members = (await c0.fetchone())[0]
            async with conn.execute("SELECT COUNT(*) FROM users") as c1:
                total_users = (await c1.fetchone())[0]
            async with conn.execute("SELECT COUNT(*) FROM wallets") as cw:
                total_wallets = (await cw.fetchone())[0]
            async with conn.execute("SELECT COUNT(*), COALESCE(SUM(amount_usd_micro), 0) FROM deposits WHERE status = 'credited'") as cd:
                dep_count, dep_usd_micro = await cd.fetchone()
            async with conn.execute("SELECT COUNT(*) FROM users WHERE card_status = 'paid'") as c2:
                paid_cards = (await c2.fetchone())[0]
            async with conn.execute("SELECT COUNT(*) FROM sim_cards WHERE status = 'sold'") as c_sim:
                sold_sims = (await c_sim.fetchone())[0]

        return {
            "total_members": int(total_members),
            "total_users": int(total_users),
            "total_wallets": int(total_wallets),
            "deposit_count": int(dep_count or 0),
            "deposit_usd_micro": int(dep_usd_micro or 0),
            "paid_cards": int(paid_cards),
            "sold_sims": int(sold_sims),
        }



    async def admin_find_user(self, identifier: str) -> dict | None:
        raw = identifier.strip()
        if not raw:
            return None
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            if raw.lstrip("-").isdigit():
                cur = await conn.execute(
                    "SELECT user_id, username, full_name, usd_balance_micro FROM users WHERE user_id = ?",
                    (int(raw),),
                )
            else:
                uname = raw.lstrip("@").lower()
                cur = await conn.execute(
                    "SELECT user_id, username, full_name, usd_balance_micro FROM users WHERE LOWER(COALESCE(username, '')) = ? LIMIT 1",
                    (uname,),
                )
            row = await cur.fetchone()
            return dict(row) if row else None

    async def admin_adjust_usd_balance(self, user_id: int, delta_micro: int) -> tuple[int, int] | None:
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT usd_balance_micro FROM users WHERE user_id = ?",
                (int(user_id),),
            )
            row = await cur.fetchone()
            if not row:
                return None
            old_micro = int(row["usd_balance_micro"] or 0)
            new_micro = max(0, old_micro + int(delta_micro))
            await conn.execute(
                "UPDATE users SET usd_balance_micro = ? WHERE user_id = ?",
                (new_micro, int(user_id)),
            )
            await conn.commit()
            return old_micro, new_micro

    async def admin_set_usd_balance(self, user_id: int, new_micro: int) -> tuple[int, int] | None:
        async with aiosqlite.connect(self.db_path) as conn:
            conn.row_factory = aiosqlite.Row
            cur = await conn.execute(
                "SELECT usd_balance_micro FROM users WHERE user_id = ?",
                (int(user_id),),
            )
            row = await cur.fetchone()
            if not row:
                return None
            old_micro = int(row["usd_balance_micro"] or 0)
            clamped = max(0, int(new_micro))
            await conn.execute(
                "UPDATE users SET usd_balance_micro = ? WHERE user_id = ?",
                (clamped, int(user_id)),
            )
            await conn.commit()
            return old_micro, clamped

db = Database(config.db_path)