import asyncio
from dataclasses import dataclass
import logging
from typing import Any
import aiohttp
from web3 import Web3

logger = logging.getLogger(__name__)

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
BALANCE_OF_SELECTOR = "0x70a08231"
ERC20_TRANSFER_SELECTOR = "0xa9059cbb"
CHAINLINK_LATEST_ROUND_SELECTOR = "0xfeaf968c"
CHAINLINK_BSC_BNB_USD = "0x0567F2323251f0Aab15c8dFb1967E4e8A7D42aeE"


class NodeRealError(RuntimeError):
    """خطای ارتباطی یا JSON-RPC از سمت NodeReal."""

    def __init__(self, message: str, code: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class RawTransferCandidate:
    txid: str
    token: str  # "USDT" or "BNB"
    category: str  # "20", "external", "internal"
    from_address: str
    to_address: str
    block_number: int
    amount_wei: int | None = None
    log_index: int | None = None
    contract_address: str | None = None
    unique_id: str | None = None


def _hex_to_int(val: Any) -> int:
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        v = val.strip()
        if not v:
            return 0
        return int(v, 16) if v.startswith(("0x", "0X")) else int(v)
    return 0


def normalize_txid(txid: str) -> str:
    val = txid.strip().lower()
    return val if val.startswith("0x") else "0x" + val


def encode_balance_of(owner_address: str) -> str:
    addr_hex = owner_address.lower().replace("0x", "").rjust(64, "0")
    return BALANCE_OF_SELECTOR + addr_hex


def encode_erc20_transfer(to_address: str, amount_wei: int) -> str:
    to_hex = to_address.lower().replace("0x", "").rjust(64, "0")
    amt_hex = hex(amount_wei)[2:].rjust(64, "0")
    return ERC20_TRANSFER_SELECTOR + to_hex + amt_hex


class NodeRealClient:
    """کلاینت غیرهمزمان NodeReal MegaNode با Retry، Backoff و پنهان‌سازی کامل API Key."""

    def __init__(
        self,
        api_key: str,
        network: str = "bsc-mainnet",
        max_retries: int = 4,
        base_backoff: float = 0.8,
        timeout_sec: float = 20.0,
    ) -> None:
        raw_keys = [k.strip() for k in str(api_key).split(",") if k.strip()]
        if not raw_keys:
            raise ValueError("حداقل یک NODEREAL_API_KEY لازم است.")
        self._api_keys: list[str] = raw_keys
        self._rr_index = 0
        self._api_key = raw_keys[0]
        self.network = network
        self._rpc_url = f"https://{network}.nodereal.io/v1/{raw_keys[0]}"
        self.max_retries = max_retries
        self.base_backoff = base_backoff
        self.timeout_sec = timeout_sec
        self._session: aiohttp.ClientSession | None = None
        self._req_id = 0

    def _next_rpc_url(self) -> str:
        key = self._api_keys[self._rr_index]
        self._rr_index = (self._rr_index + 1) % len(self._api_keys)
        return f"https://{self.network}.nodereal.io/v1/{key}"

    def _sanitize(self, text: str) -> str:
        sanitized = text
        for key in self._api_keys:
            if key and key in sanitized:
                sanitized = sanitized.replace(key, "***")
        return sanitized

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout_sec)
            )
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    async def rpc(self, method: str, params: list[Any]) -> Any:
        self._req_id += 1
        payload = {"jsonrpc": "2.0", "id": self._req_id, "method": method, "params": params}
        session = await self._get_session()

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                async with session.post(self._next_rpc_url(), json=payload) as resp:
                    if resp.status == 429 or resp.status >= 500:
                        retry_after = resp.headers.get("Retry-After")
                        delay = (
                            float(retry_after)
                            if (retry_after and retry_after.isdigit())
                            else self.base_backoff * (2 ** attempt)
                        )
                        last_err = NodeRealError(
                            f"NodeReal HTTP {resp.status} on {method}",
                            code=resp.status,
                            retryable=True,
                        )
                        if attempt < self.max_retries:
                            await asyncio.sleep(min(delay, 15.0))
                            continue
                        raise last_err

                    if resp.status != 200:
                        body_txt = self._sanitize(await resp.text())
                        raise NodeRealError(
                            f"NodeReal HTTP {resp.status} on {method}: {body_txt[:200]}",
                            code=resp.status,
                            retryable=False,
                        )

                    data = await resp.json(content_type=None)
                    if isinstance(data, dict) and data.get("error") is not None:
                        err = data["error"]
                        code = err.get("code") if isinstance(err, dict) else None
                        msg = self._sanitize(str(err.get("message") if isinstance(err, dict) else err))
                        retryable = code in {-32005, -32000, 429} and any(
                            w in msg.lower() for w in ("limit", "timeout", "busy", "too many")
                        )
                        if retryable and attempt < self.max_retries:
                            await asyncio.sleep(min(self.base_backoff * (2 ** attempt), 15.0))
                            continue
                        raise NodeRealError(f"RPC {method} error ({code}): {msg}", code=code, retryable=retryable)

                    return data.get("result")

            except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError) as exc:
                last_err = NodeRealError(
                    f"Network/timeout error on {method}: {self._sanitize(str(exc))}",
                    retryable=True,
                )
                if attempt < self.max_retries:
                    await asyncio.sleep(min(self.base_backoff * (2 ** attempt), 15.0))
                    continue
                raise last_err from exc

        if last_err:
            raise last_err
        raise NodeRealError(f"Unknown RPC failure on {method}")

    async def get_block_number(self) -> int:
        return _hex_to_int(await self.rpc("eth_blockNumber", []))

    async def get_balance(self, address: str) -> int:
        return _hex_to_int(await self.rpc("eth_getBalance", [Web3.to_checksum_address(address), "latest"]))

    async def get_erc20_balance(self, contract_address: str, owner_address: str) -> int:
        res = await self.rpc(
            "eth_call",
            [
                {"to": Web3.to_checksum_address(contract_address), "data": encode_balance_of(owner_address)},
                "latest",
            ],
        )
        return _hex_to_int(res)

    async def get_chainlink_bnb_usd_micro(self) -> int | None:
        """خواندن قیمت دقیق BNB/USD از اوراکل Chainlink روی BSC Mainnet (واحد میکرو‌دلار)."""
        if self.network != "bsc-mainnet":
            return None
        res = await self.rpc(
            "eth_call",
            [{"to": CHAINLINK_BSC_BNB_USD, "data": CHAINLINK_LATEST_ROUND_SELECTOR}, "latest"],
        )
        if not isinstance(res, str) or not res.startswith("0x") or len(res) < 2 + 64 * 2:
            return None
        answer_raw = int(res[2 + 64 : 2 + 128], 16)
        if answer_raw >= 1 << 255:
            return None
        return answer_raw // 100

    async def get_transaction_receipt(self, txid: str) -> dict | None:
        return await self.rpc("eth_getTransactionReceipt", [normalize_txid(txid)])

    async def get_transaction_by_hash(self, txid: str) -> dict | None:
        return await self.rpc("eth_getTransactionByHash", [normalize_txid(txid)])

    async def get_block_by_number(self, block_number: int, full_transactions: bool = False) -> dict | None:
        return await self.rpc("eth_getBlockByNumber", [hex(block_number), full_transactions])

    async def get_logs(self, filter_obj: dict[str, Any]) -> list[dict]:
        res = await self.rpc("eth_getLogs", [filter_obj])
        return res if isinstance(res, list) else []

    async def get_transaction_count(self, address: str, block_tag: str = "pending") -> int:
        return _hex_to_int(
            await self.rpc("eth_getTransactionCount", [Web3.to_checksum_address(address), block_tag])
        )

    async def get_gas_price(self) -> int:
        return _hex_to_int(await self.rpc("eth_gasPrice", []))

    async def estimate_gas(self, tx_obj: dict[str, Any]) -> int:
        return _hex_to_int(await self.rpc("eth_estimateGas", [tx_obj]))

    async def send_raw_transaction(self, signed_raw_hex: str) -> str:
        raw = signed_raw_hex if signed_raw_hex.startswith("0x") else "0x" + signed_raw_hex
        res = await self.rpc("eth_sendRawTransaction", [raw])
        return normalize_txid(str(res))

    async def nr_get_asset_transfers(
        self,
        to_address: str,
        from_block: int,
        to_block: int,
        categories: list[str],
        page_key: str | None = None,
        max_count: int = 100,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "fromBlock": hex(max(0, from_block)),
            "toBlock": hex(max(0, to_block)),
            "toAddress": Web3.to_checksum_address(to_address),
            "category": categories,
            "maxCount": hex(max_count),
            "excludeZeroValue": True,
        }
        if page_key:
            params["pageKey"] = page_key
        res = await self.rpc("nr_getAssetTransfers", [params])
        return res if isinstance(res, dict) else {"transfers": []}


class DepositScanner:
    """اینترفیس واحد کشف واریزی‌ها روی Mainnet (nr_getAssetTransfers) و Testnet (eth_getLogs + اسکن بلاک)."""

    def __init__(self, client: NodeRealClient, usdt_contract: str, is_testnet: bool) -> None:
        self.client = client
        self.usdt_contract = Web3.to_checksum_address(usdt_contract)
        self.is_testnet = is_testnet
        self._internal_supported = True
        self._last_effective_to: dict[str, int] = {}

    def get_last_effective_to(self, user_address: str, fallback: int) -> int:
        return self._last_effective_to.get(user_address.lower(), fallback)

    async def scan_incoming(
        self,
        user_address: str,
        from_block: int,
        to_block: int,
    ) -> list[RawTransferCandidate]:
        if to_block < from_block:
            self._last_effective_to[user_address.lower()] = to_block
            return []
        if self.is_testnet:
            self._last_effective_to[user_address.lower()] = to_block
            return await self._scan_testnet(user_address, from_block, to_block)
        return await self._scan_mainnet(user_address, from_block, to_block)

    async def _scan_mainnet(
        self,
        user_address: str,
        from_block: int,
        to_block: int,
    ) -> list[RawTransferCandidate]:
        categories = ["external", "internal", "20"] if self._internal_supported else ["external", "20"]
        backoffs = (10, 25, 60, 150, 300)
        backoff_idx = 0
        effective_to = max(0, to_block - backoffs[backoff_idx])
        if effective_to < from_block:
            self._last_effective_to[user_address.lower()] = effective_to
            return []

        results: list[RawTransferCandidate] = []
        page_key: str | None = None
        seen_pages = 0

        while seen_pages < 25:
            seen_pages += 1
            try:
                data = await self.client.nr_get_asset_transfers(
                    to_address=user_address,
                    from_block=from_block,
                    to_block=effective_to,
                    categories=categories,
                    page_key=page_key,
                )
            except NodeRealError as exc:
                err_msg = str(exc).lower()
                is_not_reached = (
                    "not reached" in err_msg
                    or "blocknum" in err_msg
                    or "block not found" in err_msg
                    or "future block" in err_msg
                )
                if is_not_reached:
                    backoff_idx += 1
                    if backoff_idx < len(backoffs):
                        effective_to = max(0, to_block - backoffs[backoff_idx])
                        if effective_to < from_block:
                            self._last_effective_to[user_address.lower()] = effective_to
                            return []
                        logger.info(
                            "NodeReal indexer behind block %s; retrying with toBlock=%s (lag=%s)",
                            to_block,
                            effective_to,
                            backoffs[backoff_idx],
                        )
                        page_key = None
                        results.clear()
                        seen_pages = 0
                        continue
                    raise
                if self._internal_supported and "internal" in categories and not exc.retryable:
                    logger.warning("Category internal unavailable on this NodeReal plan; falling back to external + 20: %s", exc)
                    self._internal_supported = False
                    categories = ["external", "20"]
                    page_key = None
                    results.clear()
                    seen_pages = 0
                    continue
                raise

            self._last_effective_to[user_address.lower()] = effective_to

            for item in data.get("transfers") or []:
                tx_hash = item.get("hash")
                if not tx_hash:
                    continue
                cat = str(item.get("category") or "").lower()
                blk = _hex_to_int(item.get("blockNum"))
                from_addr = str(item.get("from") or "")
                to_addr = str(item.get("to") or user_address)
                raw_contract = item.get("rawContract") if isinstance(item.get("rawContract"), dict) else {}
                contract_addr = raw_contract.get("address") or item.get("contractAddress")
                raw_val = raw_contract.get("value")
                if raw_val is None and isinstance(item.get("value"), str) and item.get("value", "").startswith("0x"):
                    raw_val = item.get("value")
                amount_wei = _hex_to_int(raw_val) if raw_val is not None else None
                unique_id = str(item.get("uniqueId") or item.get("id") or "") or None
                log_idx_raw = item.get("logIndex")
                log_index = _hex_to_int(log_idx_raw) if log_idx_raw is not None else None

                if cat == "20":
                    if not contract_addr or str(contract_addr).lower() != self.usdt_contract.lower():
                        continue
                    results.append(
                        RawTransferCandidate(
                            txid=normalize_txid(tx_hash),
                            token="USDT",
                            category="20",
                            from_address=from_addr,
                            to_address=to_addr,
                            block_number=blk,
                            amount_wei=amount_wei,
                            log_index=log_index,
                            contract_address=str(contract_addr),
                            unique_id=unique_id,
                        )
                    )
                elif cat in {"external", "internal"}:
                    results.append(
                        RawTransferCandidate(
                            txid=normalize_txid(tx_hash),
                            token="BNB",
                            category=cat,
                            from_address=from_addr,
                            to_address=to_addr,
                            block_number=blk,
                            amount_wei=amount_wei,
                            unique_id=unique_id,
                        )
                    )

            next_key = data.get("pageKey")
            if not next_key:
                break
            page_key = str(next_key)

        return results

    async def _scan_testnet(
        self,
        user_address: str,
        from_block: int,
        to_block: int,
    ) -> list[RawTransferCandidate]:
        """جایگزین Testnet: تشخیص USDT با eth_getLogs و BNB با اسکن بلاک‌ها."""
        results: list[RawTransferCandidate] = []
        target_lower = user_address.lower()
        padded_to = "0x" + target_lower.replace("0x", "").rjust(64, "0")

        cursor = from_block
        while cursor <= to_block:
            chunk_end = min(cursor + 499, to_block)
            logs = await self.client.get_logs(
                {
                    "fromBlock": hex(cursor),
                    "toBlock": hex(chunk_end),
                    "address": self.usdt_contract,
                    "topics": [TRANSFER_TOPIC, None, padded_to],
                }
            )
            for log in logs:
                topics = log.get("topics") or []
                from_addr = "0x" + topics[1][-40:] if len(topics) >= 2 else ""
                results.append(
                    RawTransferCandidate(
                        txid=normalize_txid(log["transactionHash"]),
                        token="USDT",
                        category="20",
                        from_address=from_addr,
                        to_address=user_address,
                        block_number=_hex_to_int(log.get("blockNumber")),
                        amount_wei=_hex_to_int(log.get("data")),
                        log_index=_hex_to_int(log.get("logIndex")),
                        contract_address=self.usdt_contract,
                    )
                )
            cursor = chunk_end + 1

        max_bnb_blocks = 200
        bnb_start = max(from_block, to_block - max_bnb_blocks + 1)
        for blk_num in range(bnb_start, to_block + 1):
            blk = await self.client.get_block_by_number(blk_num, full_transactions=True)
            if not blk:
                continue
            for tx in blk.get("transactions") or []:
                if not isinstance(tx, dict):
                    continue
                if (tx.get("to") or "").lower() != target_lower:
                    continue
                val_wei = _hex_to_int(tx.get("value"))
                if val_wei <= 0:
                    continue
                results.append(
                    RawTransferCandidate(
                        txid=normalize_txid(tx["hash"]),
                        token="BNB",
                        category="external",
                        from_address=str(tx.get("from") or ""),
                        to_address=user_address,
                        block_number=blk_num,
                        amount_wei=val_wei,
                    )
                )

        return results