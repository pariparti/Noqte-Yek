import asyncio
from dataclasses import dataclass
from decimal import Decimal
import time
import aiohttp

from bot.config import config

TRANSFER_EVENT_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# قرارداد رسمی Binance-Peg USDT روی شبکه BSC (BEP20)
BSC_USDT_CONTRACT = "0x55d398326f99059fF775485246999027B3197955"
BSC_USDT_DECIMALS = 18

BSC_RPCS = [
    "https://bsc-dataseed.binance.org/",
    "https://bsc-rpc.publicnode.com",
    "https://bsc-dataseed1.defibit.io/",
    "https://bsc-dataseed1.ninicoin.io/",
]


@dataclass
class VerificationResult:
    ok: bool
    amount: Decimal
    message: str


async def _rpc_call(session: aiohttp.ClientSession, method: str, params: list) -> dict | None:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    for rpc_url in BSC_RPCS:
        try:
            async with session.post(rpc_url, json=body) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, dict) and "result" in data:
                        return data
        except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ValueError):
            continue
    return None


async def verify_bsc_usdt_transaction(
    tx_hash: str,
    min_amount: Decimal | None = None,
) -> VerificationResult:
    wallet = config.wallet_bep20
    if not wallet:
        return VerificationResult(
            False, Decimal("0"), "آدرس کیف پول BSC (BEP20) در تنظیمات ثبت نشده است."
        )

    required_amount = min_amount if min_amount is not None else config.required_usdt
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        receipt_resp = await _rpc_call(session, "eth_getTransactionReceipt", [tx_hash])
        if receipt_resp is None:
            return VerificationResult(
                False,
                Decimal("0"),
                "خطا در اتصال به شبکه BSC (BEP20). لطفاً چند لحظه بعد دوباره تلاش کنید.",
            )

        receipt = receipt_resp.get("result")
        if not receipt:
            return VerificationResult(
                False,
                Decimal("0"),
                "تراکنش هنوز در شبکه BSC (BEP20) یافت نشد یا در حال تایید است. چند لحظه بعد دوباره ارسال کنید.",
            )

        if receipt.get("status") != "0x1":
            return VerificationResult(
                False, Decimal("0"), "این تراکنش در شبکه ناموفق (Failed) بوده است."
            )

        total_amount = Decimal("0")
        target_wallet = wallet.lower()
        target_contract = BSC_USDT_CONTRACT.lower()

        for log in receipt.get("logs") or []:
            if log.get("address", "").lower() != target_contract:
                continue
            topics = log.get("topics") or []
            if len(topics) < 3:
                continue
            if topics[0].lower() != TRANSFER_EVENT_TOPIC:
                continue

            to_addr = "0x" + topics[2][-40:].lower()
            if to_addr != target_wallet:
                continue

            raw_hex = log.get("data") or "0x0"
            try:
                raw_val = int(raw_hex, 16) if raw_hex != "0x" else 0
            except (ValueError, TypeError):
                raw_val = 0
            total_amount += Decimal(raw_val) / (Decimal(10) ** BSC_USDT_DECIMALS)

        if total_amount <= 0:
            return VerificationResult(
                False,
                Decimal("0"),
                "در این تراکنش هیچ واریز USDT رسمی به کیف پول BSC (BEP20) دات‌وان ثبت نشده است.",
            )

        block_number = receipt.get("blockNumber")
        if block_number:
            block_resp = await _rpc_call(session, "eth_getBlockByNumber", [block_number, False])
            if (
                block_resp
                and isinstance(block_resp.get("result"), dict)
                and block_resp["result"].get("timestamp")
            ):
                block_ts = int(block_resp["result"]["timestamp"], 16)
                if time.time() - block_ts > config.tx_max_age_hours * 3600:
                    return VerificationResult(
                        False, total_amount, "این تراکنش قدیمی است و قابل ثبت برای سفارش جدید نیست."
                    )

        if total_amount < required_amount:
            return VerificationResult(
                False,
                total_amount,
                f"مبلغ واریزی ({total_amount:.2f} USDT) کمتر از مبلغ الزامی ({required_amount} USDT) است.",
            )

        return VerificationResult(True, total_amount, "تراکنش با موفقیت تایید شد.")