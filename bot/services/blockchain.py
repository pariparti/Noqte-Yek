import asyncio
from dataclasses import dataclass
from decimal import Decimal
import time
import aiohttp

from bot.config import config

TRANSFER_EVENT_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

USDT_CONTRACTS = {
    "TRC20": ("TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t", 6),
    "BEP20": ("0x55d398326f99059fF775485246999027B3197955", 18),
    "POLYGON": ("0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
}

EVM_RPCS = {
    "BEP20": [
        "https://bsc-dataseed.binance.org/",
        "https://bsc-rpc.publicnode.com",
        "https://bsc-dataseed1.defibit.io/",
    ],
    "POLYGON": [
        "https://polygon-bor-rpc.publicnode.com",
        "https://polygon-rpc.com/",
    ],
}


@dataclass
class VerificationResult:
    ok: bool
    amount: Decimal
    message: str


async def verify_usdt_transaction(network: str, tx_hash: str) -> VerificationResult:
    wallet = config.wallets.get(network)
    if not wallet:
        return VerificationResult(False, Decimal("0"), "کیف پول این شبکه در تنظیمات ثبت نشده است.")

    if network == "TRC20":
        return await _verify_trc20(wallet, tx_hash)
    if network in EVM_RPCS:
        return await _verify_evm(network, wallet, tx_hash)

    return VerificationResult(False, Decimal("0"), "شبکه انتخاب‌شده پشتیبانی نمی‌شود.")


async def _verify_trc20(wallet: str, tx_hash: str) -> VerificationResult:
    contract, default_decimals = USDT_CONTRACTS["TRC20"]
    url = f"https://api.trongrid.io/v1/accounts/{wallet}/transactions/trc20"
    headers = {}
    if config.trongrid_api_key:
        headers["TRON-PRO-API-KEY"] = config.trongrid_api_key

    timeout = aiohttp.ClientTimeout(total=15)
    target_hash = tx_hash.lower()

    try:
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            params = {
                "only_confirmed": "true",
                "only_to": "true",
                "limit": "50",
                "contract_address": contract,
            }
            async with session.get(url, params=params) as resp:
                if resp.status != 200:
                    return VerificationResult(
                        False, Decimal("0"), "خطا در ارتباط با شبکه Tron. لطفاً کمی بعد دوباره تلاش کنید."
                    )
                payload = await resp.json()

            for item in payload.get("data", []):
                if item.get("transaction_id", "").lower() != target_hash:
                    continue
                if item.get("to") != wallet or item.get("type") != "Transfer":
                    continue

                raw_value = item.get("value")
                if raw_value is None:
                    continue

                decimals = int(item.get("token_info", {}).get("decimals", default_decimals))
                amount = Decimal(str(raw_value)) / (Decimal(10) ** decimals)
                tx_ts_sec = int(item.get("block_timestamp", 0)) / 1000

                if time.time() - tx_ts_sec > config.tx_max_age_hours * 3600:
                    return VerificationResult(
                        False, amount, "این تراکنش قدیمی است و قابل ثبت برای سفارش جدید نیست."
                    )

                if amount < config.required_usdt:
                    return VerificationResult(
                        False,
                        amount,
                        f"مبلغ واریزی ({amount:.2f} USDT) کمتر از مقدار الزامی ({config.required_usdt} USDT) است.",
                    )

                return VerificationResult(True, amount, "تراکنش با موفقیت تایید شد.")

            params["only_confirmed"] = "false"
            async with session.get(url, params=params) as resp2:
                if resp2.status == 200:
                    payload2 = await resp2.json()
                    for item in payload2.get("data", []):
                        if item.get("transaction_id", "").lower() == target_hash:
                            return VerificationResult(
                                False,
                                Decimal("0"),
                                "تراکنش شما در شبکه ترون دیده شد اما هنوز نهایی (Confirmed) نشده است. "
                                "لطفاً حدود ۱ دقیقه صبر کرده و دوباره کد تراکنش را ارسال کنید.",
                            )

    except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ValueError):
        return VerificationResult(
            False, Decimal("0"), "اتصال به سرور استعلام شبکه Tron برقرار نشد یا زمان پاسخ‌دهی به پایان رسید. مجدداً تلاش کنید."
        )

    return VerificationResult(
        False,
        Decimal("0"),
        "تراکنش USDT معتبری با این شناسه به مقصد کیف پول DotOne یافت نشد. لطفاً شبکه و TXID را بررسی کنید.",
    )


async def _rpc_call(session: aiohttp.ClientSession, urls: list[str], method: str, params: list) -> dict | None:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    for rpc_url in urls:
        try:
            async with session.post(rpc_url, json=body) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if isinstance(data, dict) and "result" in data:
                        return data
        except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ValueError):
            continue
    return None


async def _verify_evm(network: str, wallet: str, tx_hash: str) -> VerificationResult:
    contract, decimals = USDT_CONTRACTS[network]
    rpcs = EVM_RPCS[network]
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        receipt_resp = await _rpc_call(session, rpcs, "eth_getTransactionReceipt", [tx_hash])
        if receipt_resp is None:
            return VerificationResult(
                False, Decimal("0"), f"خطا در اتصال به شبکه {network}. لطفاً کمی بعد تلاش کنید."
            )

        receipt = receipt_resp.get("result")
        if not receipt:
            return VerificationResult(
                False, Decimal("0"), "تراکنش هنوز در شبکه یافت نشد یا در حال تایید است. چند لحظه بعد دوباره ارسال کنید."
            )

        if receipt.get("status") != "0x1":
            return VerificationResult(False, Decimal("0"), "این تراکنش در شبکه ناموفق (Failed) بوده است.")

        total_amount = Decimal("0")
        target_wallet = wallet.lower()
        target_contract = contract.lower()

        for log in receipt.get("logs", []):
            if log.get("address", "").lower() != target_contract:
                continue
            topics = log.get("topics", [])
            if len(topics) < 3:
                continue
            if topics[0].lower() != TRANSFER_EVENT_TOPIC:
                continue

            to_addr = "0x" + topics[2][-40:].lower()
            if to_addr != target_wallet:
                continue

            raw_hex = log.get("data") or "0x0"
            raw_val = int(raw_hex, 16) if raw_hex != "0x" else 0
            total_amount += Decimal(raw_val) / (Decimal(10) ** decimals)

        if total_amount <= 0:
            return VerificationResult(
                False,
                Decimal("0"),
                "در این تراکنش هیچ واریز USDT رسمی به کیف پول DotOne ثبت نشده است.",
            )

        block_number = receipt.get("blockNumber")
        if block_number:
            block_resp = await _rpc_call(
                session, rpcs, "eth_getBlockByNumber", [block_number, False]
            )
            if block_resp and block_resp.get("result"):
                block_ts = int(block_resp["result"]["timestamp"], 16)
                if time.time() - block_ts > config.tx_max_age_hours * 3600:
                    return VerificationResult(
                        False, total_amount, "این تراکنش قدیمی است و قابل ثبت نیست."
                    )

        if total_amount < config.required_usdt:
            return VerificationResult(
                False,
                total_amount,
                f"مبلغ واریزی ({total_amount:.2f} USDT) کمتر از مقدار الزامی ({config.required_usdt} USDT) است.",
            )

        return VerificationResult(True, total_amount, "تراکنش با موفقیت تایید شد.")