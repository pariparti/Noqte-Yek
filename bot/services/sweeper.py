import asyncio
import logging
from typing import Awaitable, Callable
from eth_account import Account
from web3 import Web3

from bot.config import Config
from bot.database import Database
from bot.services.hd_wallet import derive_user_signer
from bot.services.nodereal import NodeRealClient, encode_erc20_transfer, normalize_txid
from bot.services.price_feed import BnbPriceOracle, format_wei, usd_to_bnb_wei

logger = logging.getLogger(__name__)

MIN_GAS_PRICE_WEI = 100_000_000  # 0.1 Gwei floor
DEFAULT_ERC20_GAS_LIMIT = 75_000
BNB_TRANSFER_GAS_LIMIT = 21_000


def _raw_tx_hex(signed_tx) -> str:
    raw = getattr(signed_tx, "raw_transaction", None) or signed_tx.rawTransaction
    hx = raw.hex()
    return hx if hx.startswith("0x") else "0x" + hx


def _signed_hash(signed_tx) -> str:
    return normalize_txid(signed_tx.hash.hex())


class SweepManager:
    def __init__(
        self,
        cfg: Config,
        database: Database,
        rpc: NodeRealClient,
        price_oracle: BnbPriceOracle,
        notify_admins: Callable[[str], Awaitable[None]] | None = None,
        max_retries: int = 5,
        confirm_poll_sec: float = 3.0,
        confirm_timeout_sec: float = 180.0,
    ) -> None:
        self.cfg = cfg
        self.db = database
        self.rpc = rpc
        self.price_oracle = price_oracle
        self.notify_admins = notify_admins
        self.max_retries = max_retries
        self.confirm_poll_sec = confirm_poll_sec
        self.confirm_timeout_sec = confirm_timeout_sec

        self._master_lock = asyncio.Lock()
        self._wake_event = asyncio.Event()
        self._low_bnb_alerted = False

    async def trigger(self) -> None:
        self._wake_event.set()

    async def run_forever(self) -> None:
        logger.info("SweepManager worker started.")
        try:
            while True:
                await self.process_pending_sweeps()
                self._wake_event.clear()
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=60.0)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            logger.info("SweepManager worker stopped cleanly.")
            raise

    async def process_pending_sweeps(self) -> None:
        sweeps = await self.db.get_actionable_sweeps(max_retries=self.max_retries)
        for sweep in sweeps:
            await self.run_single_sweep(sweep)

    async def _wait_for_tx_confirmation(self, txid: str) -> bool:
        elapsed = 0.0
        while elapsed < self.confirm_timeout_sec:
            receipt = await self.rpc.get_transaction_receipt(txid)
            if receipt:
                if receipt.get("status") == "0x1":
                    await self.db.update_internal_transfer_status(txid, "confirmed")
                    return True
                await self.db.update_internal_transfer_status(txid, "failed")
                return False
            await asyncio.sleep(self.confirm_poll_sec)
            elapsed += self.confirm_poll_sec
        return False

    async def _check_existing_pending_tx(self, sweep_id: int, transfer_type: str) -> str:
        existing = await self.db.get_pending_internal_transfer(sweep_id, transfer_type)
        if not existing:
            return "none"

        txid = existing["txid"]
        receipt = await self.rpc.get_transaction_receipt(txid)
        if receipt:
            if receipt.get("status") == "0x1":
                await self.db.update_internal_transfer_status(txid, "confirmed")
                return "confirmed"
            await self.db.update_internal_transfer_status(txid, "failed")
            return "none"

        tx_obj = await self.rpc.get_transaction_by_hash(txid)
        if tx_obj:
            ok = await self._wait_for_tx_confirmation(txid)
            return "confirmed" if ok else "pending"

        await self.db.update_internal_transfer_status(txid, "dropped")
        return "none"

    async def _safe_broadcast(self, txid: str, raw_hex: str) -> str:
        try:
            return await self.rpc.send_raw_transaction(raw_hex)
        except Exception as exc:
            err_lower = str(exc).lower()
            if "already known" in err_lower or "known transaction" in err_lower:
                return txid
            existing = await self.rpc.get_transaction_by_hash(txid)
            if existing:
                return txid
            raise

    async def _alert(self, text: str) -> None:
        if self.notify_admins:
            try:
                await self.notify_admins(text)
            except Exception as exc:
                logger.warning("ارسال هشدار ادمین ناموفق بود: %s", exc)

    async def run_single_sweep(self, sweep: dict) -> bool:
        sweep_id = int(sweep["id"])
        user_id = int(sweep["user_id"])
        step = str(sweep["current_step"])
        retries = int(sweep["retries"])

        wallet = await self.db.get_wallet(user_id)
        if not wallet:
            await self.db.update_sweep(sweep_id, status="failed", last_error="Wallet not found")
            return False

        user_addr = Web3.to_checksum_address(wallet["address"])
        master_addr = Web3.to_checksum_address(self.cfg.master_wallet_address)
        await self.db.update_sweep(sweep_id, status="in_progress")

        try:
            gas_price = max(int((await self.rpc.get_gas_price()) * 1.15), MIN_GAS_PRICE_WEI)

            # مرحله ۱: شارژ گس BNB در صورت نیاز
            if step == "topup_gas":
                prior = await self._check_existing_pending_tx(sweep_id, "gas_topup")
                if prior == "confirmed":
                    step = "sweep_usdt"
                    await self.db.update_sweep(sweep_id, current_step=step)
                elif prior == "pending":
                    raise RuntimeError("تراکنش شارژ گس قبلی هنوز در انتظار تایید است.")
                else:
                    usdt_bal = await self.rpc.get_erc20_balance(self.cfg.usdt_contract, user_addr)
                    if usdt_bal == 0:
                        step = "sweep_bnb"
                        await self.db.update_sweep(sweep_id, current_step=step)
                    else:
                        user_bnb = await self.rpc.get_balance(user_addr)
                        needed_gas_wei = DEFAULT_ERC20_GAS_LIMIT * gas_price
                        if user_bnb >= needed_gas_wei:
                            step = "sweep_usdt"
                            await self.db.update_sweep(sweep_id, current_step=step)
                        else:
                            bnb_price_micro, _ = await self.price_oracle.get_bnb_usd_micro()
                            topup_wei = max(
                                usd_to_bnb_wei(self.cfg.gas_topup_usd, bnb_price_micro),
                                int(needed_gas_wei * 1.35),
                            )

                            async with self._master_lock:
                                master_bnb = await self.rpc.get_balance(master_addr)
                                if master_bnb < self.cfg.low_master_bnb_wei and not self._low_bnb_alerted:
                                    self._low_bnb_alerted = True
                                    await self._alert(
                                        f"⚠️ <b>هشدار موجودی پایین BNB در ولت مادر</b>\n"
                                        f"موجودی فعلی: <code>{format_wei(master_bnb, 18, 5)} BNB</code>\n"
                                        "لطفاً ولت مادر را برای ادامه تجمیع خودکار شارژ کنید."
                                    )
                                elif master_bnb >= self.cfg.low_master_bnb_wei:
                                    self._low_bnb_alerted = False

                                if master_bnb < topup_wei + (BNB_TRANSFER_GAS_LIMIT * gas_price):
                                    raise RuntimeError("موجودی BNB ولت مادر برای ارسال گس کافی نیست.")

                                master_nonce = await self.rpc.get_transaction_count(master_addr, "pending")
                                tx_dict = {
                                    "chainId": self.cfg.chain_id,
                                    "nonce": master_nonce,
                                    "to": user_addr,
                                    "value": topup_wei,
                                    "gas": BNB_TRANSFER_GAS_LIMIT,
                                    "gasPrice": gas_price,
                                }
                                signed = Account.sign_transaction(tx_dict, self.cfg.master_wallet_private_key)
                                txid = _signed_hash(signed)

                                await self.db.record_internal_transfer(
                                    sweep_id=sweep_id,
                                    transfer_type="gas_topup",
                                    from_address=master_addr,
                                    to_address=user_addr,
                                    amount_wei=topup_wei,
                                    txid=txid,
                                    status="broadcasting",
                                )
                                await self._safe_broadcast(txid, _raw_tx_hex(signed))
                                await self.db.update_internal_transfer_status(txid, "pending")

                            if not await self._wait_for_tx_confirmation(txid):
                                raise RuntimeError(f"تایید تراکنش شارژ گس ({txid}) زمان‌بر شد یا ناموفق بود.")

                            step = "sweep_usdt"
                            await self.db.update_sweep(sweep_id, current_step=step)

            # مرحله ۲: انتقال کامل USDT به ولت مادر
            if step == "sweep_usdt":
                prior = await self._check_existing_pending_tx(sweep_id, "usdt_sweep")
                if prior == "confirmed":
                    step = "sweep_bnb"
                    await self.db.update_sweep(sweep_id, current_step=step)
                elif prior == "pending":
                    raise RuntimeError("تراکنش انتقال USDT قبلی هنوز در انتظار تایید است.")
                else:
                    usdt_bal = await self.rpc.get_erc20_balance(self.cfg.usdt_contract, user_addr)
                    if usdt_bal > 0:
                        data_hex = encode_erc20_transfer(master_addr, usdt_bal)
                        try:
                            est = await self.rpc.estimate_gas(
                                {"from": user_addr, "to": self.cfg.usdt_contract, "data": data_hex}
                            )
                            gas_limit = max(int(est * 1.25), 65_000)
                        except Exception:
                            gas_limit = DEFAULT_ERC20_GAS_LIMIT

                        user_bnb = await self.rpc.get_balance(user_addr)
                        if user_bnb < gas_limit * gas_price:
                            await self.db.update_sweep(sweep_id, current_step="topup_gas", status="pending")
                            return False

                        user_signer = derive_user_signer(self.cfg.hd_seed, int(wallet["derivation_index"]))
                        user_nonce = await self.rpc.get_transaction_count(user_addr, "pending")
                        tx_dict = {
                            "chainId": self.cfg.chain_id,
                            "nonce": user_nonce,
                            "to": self.cfg.usdt_contract,
                            "value": 0,
                            "data": data_hex,
                            "gas": gas_limit,
                            "gasPrice": gas_price,
                        }
                        signed = user_signer.sign_transaction(tx_dict)
                        txid = _signed_hash(signed)

                        await self.db.record_internal_transfer(
                            sweep_id=sweep_id,
                            transfer_type="usdt_sweep",
                            from_address=user_addr,
                            to_address=master_addr,
                            amount_wei=usdt_bal,
                            txid=txid,
                            status="broadcasting",
                        )
                        await self._safe_broadcast(txid, _raw_tx_hex(signed))
                        await self.db.update_internal_transfer_status(txid, "pending")

                        if not await self._wait_for_tx_confirmation(txid):
                            raise RuntimeError(f"تایید تراکنش انتقال USDT ({txid}) زمان‌بر شد یا ناموفق بود.")

                    step = "sweep_bnb"
                    await self.db.update_sweep(sweep_id, current_step=step)

            # مرحله ۳: انتقال کل BNB باقی‌مانده منهای کارمزد به ولت مادر
            if step == "sweep_bnb":
                prior = await self._check_existing_pending_tx(sweep_id, "bnb_sweep")
                if prior == "confirmed":
                    await self.db.update_sweep(sweep_id, current_step="done", status="completed", last_error="")
                    return True
                elif prior == "pending":
                    raise RuntimeError("تراکنش انتقال BNB قبلی هنوز در انتظار تایید است.")
                else:
                    user_bnb = await self.rpc.get_balance(user_addr)
                    fee_wei = BNB_TRANSFER_GAS_LIMIT * gas_price
                    send_val = user_bnb - fee_wei

                    if send_val > fee_wei:
                        user_signer = derive_user_signer(self.cfg.hd_seed, int(wallet["derivation_index"]))
                        user_nonce = await self.rpc.get_transaction_count(user_addr, "pending")
                        tx_dict = {
                            "chainId": self.cfg.chain_id,
                            "nonce": user_nonce,
                            "to": master_addr,
                            "value": send_val,
                            "gas": BNB_TRANSFER_GAS_LIMIT,
                            "gasPrice": gas_price,
                        }
                        signed = user_signer.sign_transaction(tx_dict)
                        txid = _signed_hash(signed)

                        await self.db.record_internal_transfer(
                            sweep_id=sweep_id,
                            transfer_type="bnb_sweep",
                            from_address=user_addr,
                            to_address=master_addr,
                            amount_wei=send_val,
                            txid=txid,
                            status="broadcasting",
                        )
                        await self._safe_broadcast(txid, _raw_tx_hex(signed))
                        await self.db.update_internal_transfer_status(txid, "pending")

                        if not await self._wait_for_tx_confirmation(txid):
                            raise RuntimeError(f"تایید تراکنش انتقال BNB ({txid}) زمان‌بر شد یا ناموفق بود.")

                    await self.db.update_sweep(sweep_id, current_step="done", status="completed", last_error="")
                    return True

            return True

        except Exception as exc:
            new_retries = retries + 1
            new_status = "failed" if new_retries >= self.max_retries else "pending"
            await self.db.update_sweep(
                sweep_id,
                current_step=step,
                status=new_status,
                retries=new_retries,
                last_error=str(exc),
            )
            logger.error("خطا در تجمیع #%s (کاربر %s، مرحله %s، تلاش %s): %s", sweep_id, user_id, step, new_retries, exc)

            if new_retries >= 3:
                await self._alert(
                    f"🚨 <b>هشدار خطای مکرر در تجمیع (Sweep #{sweep_id})</b>\n"
                    f"• <b>کاربر:</b> <code>{user_id}</code>\n"
                    f"• <b>مرحله:</b> <code>{step}</code> | <b>تلاش:</b> {new_retries}/{self.max_retries}\n"
                    f"• <b>خطا:</b> <code>{str(exc)[:250]}</code>"
                )
            return False