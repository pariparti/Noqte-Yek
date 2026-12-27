import asyncio
from dataclasses import dataclass, field
import logging
import time
from typing import Awaitable, Callable

from bot.config import Config
from bot.database import Database
from bot.services.nodereal import (
    DepositScanner,
    NodeRealClient,
    NodeRealError,
    TRANSFER_TOPIC,
    _hex_to_int,
    normalize_txid,
)
from bot.services.price_feed import BnbPriceOracle, wei_to_usd_micro

logger = logging.getLogger(__name__)


@dataclass
class CreditedItem:
    token: str
    amount_wei: int
    amount_usd_micro: int
    txid: str
    log_index: int


@dataclass
class PendingConfirmationItem:
    token: str
    txid: str
    confirmations: int
    required: int


@dataclass
class ProcessPaymentResult:
    state: str  # "credited", "waiting_confirmations", "not_found", "rate_limited", "busy", "error"
    credited: list[CreditedItem] = field(default_factory=list)
    pending: list[PendingConfirmationItem] = field(default_factory=list)
    message: str = ""
    retry_after_sec: int = 0


class DepositProcessor:
    def __init__(
        self,
        cfg: Config,
        database: Database,
        rpc: NodeRealClient,
        scanner: DepositScanner,
        price_oracle: BnbPriceOracle,
        on_sweep_queued: Callable[[], Awaitable[None]] | None = None,
        cooldown_sec: float = 20.0,
    ) -> None:
        self.cfg = cfg
        self.db = database
        self.rpc = rpc
        self.scanner = scanner
        self.price_oracle = price_oracle
        self.on_sweep_queued = on_sweep_queued
        self.cooldown_sec = cooldown_sec
        self._user_locks: dict[int, asyncio.Lock] = {}
        self._last_click: dict[int, float] = {}

    def _get_lock(self, user_id: int) -> asyncio.Lock:
        lock = self._user_locks.get(user_id)
        if lock is None:
            lock = asyncio.Lock()
            self._user_locks[user_id] = lock
        return lock

    async def process_user_deposits(self, user_id: int) -> ProcessPaymentResult:
        lock = self._get_lock(user_id)
        if lock.locked():
            return ProcessPaymentResult(
                state="busy",
                message="درخواست قبلی شما هنوز در حال بررسی است؛ لطفاً چند لحظه صبر کنید.",
            )

        now_mono = time.monotonic()
        elapsed = now_mono - self._last_click.get(user_id, 0.0)
        if elapsed < self.cooldown_sec:
            wait_sec = max(1, int(self.cooldown_sec - elapsed))
            return ProcessPaymentResult(
                state="rate_limited",
                retry_after_sec=wait_sec,
                message=f"لطفاً {wait_sec} ثانیه دیگر مجدداً دکمه بررسی پرداخت را بزنید.",
            )

        async with lock:
            self._last_click[user_id] = time.monotonic()
            try:
                return await self._process_locked(user_id)
            except NodeRealError as exc:
                logger.error("خطای NodeReal هنگام بررسی واریز کاربر %s: %s", user_id, exc)
                return ProcessPaymentResult(
                    state="error",
                    message="ارتباط با شبکه BSC موقتاً شلوغ است. لطفاً یک دقیقه دیگر مجدداً تلاش کنید.",
                )
            except Exception as exc:
                logger.exception("خطای پیش‌بینی‌نشده در پردازش واریز کاربر %s: %s", user_id, exc)
                return ProcessPaymentResult(
                    state="error",
                    message="خطا در بررسی تراکنش‌ها. لطفاً دقایقی دیگر دوباره تلاش کنید.",
                )

    async def _process_locked(self, user_id: int) -> ProcessPaymentResult:
        latest_block = await self.rpc.get_block_number()
        wallet = await self.db.get_or_create_wallet(
            user_id=user_id,
            hd_seed=self.cfg.hd_seed,
            initial_block=max(0, latest_block - 5),
        )
        user_addr = wallet["address"]
        user_addr_lower = user_addr.lower()
        master_lower = self.cfg.master_wallet_address.lower()
        usdt_lower = self.cfg.usdt_contract.lower()

        from_block = int(wallet["last_scanned_block"])
        if from_block == 0 and latest_block > 100 and self.cfg.is_testnet:
            from_block = latest_block - 100

        candidates = await self.scanner.scan_incoming(user_addr, from_block, latest_block)
        effective_to = (
            self.scanner.get_last_effective_to(user_addr, latest_block)
            if hasattr(self.scanner, "get_last_effective_to")
            else latest_block
        )
        if not candidates:
            safe_head = max(from_block, min(effective_to, latest_block - self.cfg.min_confirmations))
            await self.db.update_wallet_scanned_block(user_id, safe_head)
            return ProcessPaymentResult(
                state="not_found",
                message="واریز جدیدی روی آدرس اختصاصی شما یافت نشد. اگر به‌تازگی واریز کرده‌اید، ۳۰ ثانیه صبر کرده و دوباره بررسی کنید.",
            )

        # مرتب‌سازی قطعی برای تخصیص پایدار ایندکس تراکنش‌های داخلی در تلاش‌های مجدد
        candidates.sort(
            key=lambda c: (c.block_number, c.txid, c.category, c.unique_id or "", c.log_index or 0)
        )

        receipt_cache: dict[str, dict | None] = {}
        tx_cache: dict[str, dict | None] = {}
        block_ts_cache: dict[int, int] = {}
        internal_bnb_idx: dict[str, int] = {}
        bnb_price_micro: int | None = None

        credited_items: list[CreditedItem] = []
        pending_items: list[PendingConfirmationItem] = []
        earliest_pending_block: int | None = None
        seen_tx_categories: set[tuple[str, str]] = set()

        for cand in candidates:
            txid = normalize_txid(cand.txid)
            if cand.from_address and cand.from_address.lower() == master_lower:
                continue
            if await self.db.is_internal_tx(txid):
                continue

            if cand.token == "USDT":
                if (txid, "20") in seen_tx_categories:
                    continue
                seen_tx_categories.add((txid, "20"))
            elif cand.category == "external":
                if (txid, "external") in seen_tx_categories:
                    continue
                seen_tx_categories.add((txid, "external"))

            if txid not in receipt_cache:
                receipt_cache[txid] = await self.rpc.get_transaction_receipt(txid)
            receipt = receipt_cache[txid]

            if not receipt:
                p_blk = cand.block_number or latest_block
                earliest_pending_block = p_blk if earliest_pending_block is None else min(earliest_pending_block, p_blk)
                pending_items.append(
                    PendingConfirmationItem(cand.token, txid, 0, self.cfg.min_confirmations)
                )
                continue

            if receipt.get("status") != "0x1":
                continue
            if str(receipt.get("from") or "").lower() == master_lower:
                continue

            blk_num = _hex_to_int(receipt.get("blockNumber"))
            confirmations = max(0, latest_block - blk_num + 1)
            if confirmations < self.cfg.min_confirmations:
                earliest_pending_block = blk_num if earliest_pending_block is None else min(earliest_pending_block, blk_num)
                pending_items.append(
                    PendingConfirmationItem(cand.token, txid, confirmations, self.cfg.min_confirmations)
                )
                continue

            if blk_num not in block_ts_cache:
                blk_obj = await self.rpc.get_block_by_number(blk_num, full_transactions=False)
                block_ts_cache[blk_num] = _hex_to_int(blk_obj.get("timestamp")) if blk_obj else int(time.time())
            tx_ts = block_ts_cache[blk_num]

            if cand.token == "USDT":
                for log in receipt.get("logs") or []:
                    if str(log.get("address") or "").lower() != usdt_lower:
                        continue
                    topics = log.get("topics") or []
                    if len(topics) < 3 or str(topics[0]).lower() != TRANSFER_TOPIC:
                        continue
                    log_from = "0x" + topics[1][-40:].lower()
                    log_to = "0x" + topics[2][-40:].lower()
                    if log_to != user_addr_lower or log_from == master_lower:
                        continue

                    amount_wei = _hex_to_int(log.get("data"))
                    if amount_wei <= 0:
                        continue
                    usd_micro = wei_to_usd_micro(amount_wei, "USDT")
                    if usd_micro < self.cfg.min_deposit_usd_micro:
                        continue

                    log_index = _hex_to_int(log.get("logIndex"))
                    inserted = await self.db.credit_deposit_atomic(
                        user_id=user_id,
                        token="USDT",
                        amount_wei=amount_wei,
                        amount_usd_micro=usd_micro,
                        txid=txid,
                        log_index=log_index,
                        block_number=blk_num,
                        tx_timestamp=tx_ts,
                    )
                    if inserted:
                        credited_items.append(CreditedItem("USDT", amount_wei, usd_micro, txid, log_index))

            elif cand.token == "BNB":
                if cand.category == "external":
                    if txid not in tx_cache:
                        tx_cache[txid] = await self.rpc.get_transaction_by_hash(txid)
                    tx_obj = tx_cache[txid]
                    if not tx_obj:
                        continue
                    if str(tx_obj.get("from") or "").lower() == master_lower:
                        continue
                    if str(tx_obj.get("to") or "").lower() != user_addr_lower:
                        continue
                    amount_wei = _hex_to_int(tx_obj.get("value"))
                    log_index = -1
                else:
                    if str(cand.to_address).lower() != user_addr_lower:
                        continue
                    amount_wei = int(cand.amount_wei or 0)
                    next_neg = internal_bnb_idx.get(txid, -1) - 1
                    internal_bnb_idx[txid] = next_neg
                    log_index = next_neg

                if amount_wei <= 0:
                    continue

                if bnb_price_micro is None:
                    bnb_price_micro, _ = await self.price_oracle.get_bnb_usd_micro()
                usd_micro = wei_to_usd_micro(amount_wei, "BNB", bnb_price_micro)
                if usd_micro < self.cfg.min_deposit_usd_micro:
                    continue

                inserted = await self.db.credit_deposit_atomic(
                    user_id=user_id,
                    token="BNB",
                    amount_wei=amount_wei,
                    amount_usd_micro=usd_micro,
                    txid=txid,
                    log_index=log_index,
                    block_number=blk_num,
                    tx_timestamp=tx_ts,
                )
                if inserted:
                    credited_items.append(CreditedItem("BNB", amount_wei, usd_micro, txid, log_index))

        if earliest_pending_block is not None:
            safe_next = max(from_block, min(latest_block - self.cfg.min_confirmations, earliest_pending_block - 1))
        else:
            safe_next = max(from_block, latest_block - self.cfg.min_confirmations)
        await self.db.update_wallet_scanned_block(user_id, safe_next)

        if credited_items and self.on_sweep_queued:
            try:
                await self.on_sweep_queued()
            except Exception as exc:
                logger.warning("خطا در بیدار کردن صف تجمیع: %s", exc)

        if credited_items:
            return ProcessPaymentResult(
                state="credited",
                credited=credited_items,
                pending=pending_items,
                message="واریزی جدید با موفقیت تایید و به موجودی دلاری شما اضافه شد.",
            )
        if pending_items:
            return ProcessPaymentResult(
                state="waiting_confirmations",
                pending=pending_items,
                message="تراکنش شما روی شبکه BSC مشاهده شد و در انتظار تکمیل تاییدیه‌های شبکه است.",
            )
        return ProcessPaymentResult(
            state="not_found",
            message="واریز جدید و معتبری روی آدرس اختصاصی شما یافت نشد.",
        )