import asyncio
from decimal import Decimal
import os
import tempfile
import pytest
from eth_account import Account
from web3 import Web3

from bot.config import Config
from bot.database import Database
from bot.services.deposit_processor import DepositProcessor
from bot.services.nodereal import NodeRealError, RawTransferCandidate, TRANSFER_TOPIC
from bot.services.sweeper import SweepManager

TEST_SEED = "abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
MASTER_ACCT = Account.create()
FAKE_TOKEN = "0x1111111111111111111111111111111111111111"
REAL_USDT = Web3.to_checksum_address("0x55d398326f99059fF775485246999027B3197955")


def make_test_config(db_path: str) -> Config:
    return Config(
        bot_token="123:test",
        admin_ids={1},
        required_channel_id="",
        required_channel_url="",
        data_channel_id="",
        buyers_channel_id="",
        support_username="@test",
        nodereal_api_key="dummy_key",
        bsc_network="bsc-mainnet",
        hd_seed=TEST_SEED,
        master_wallet_address=Web3.to_checksum_address(MASTER_ACCT.address),
        master_wallet_private_key=MASTER_ACCT.key.hex(),
        usdt_contract=REAL_USDT,
        gas_topup_usd=Decimal("1"),
        min_confirmations=15,
        min_deposit_usd_micro=500_000,
        low_master_bnb_wei=2 * 10**16,
        required_usdt=Decimal("100"),
        bonus_min_usdt=Decimal("150"),
        bonus_rate_percent=Decimal("9"),
        bonus_deduct_base=True,
        promo_total_slots=10000,
        promo_base_count=0,
        scheduled_broadcast_enabled=False,
        scheduled_broadcast_hour=18,
        scheduled_broadcast_minute=0,
        scheduled_broadcast_to_channel=False,
        db_path=db_path,
    )


class FakeOracle:
    async def get_bnb_usd_micro(self, force_refresh: bool = False):
        return 600_000_000, "MockOracle"


class FakeRpc:
    def __init__(self):
        self.latest_block = 1000
        self.receipts = {}
        self.txs = {}
        self.bnb_balances = {MASTER_ACCT.address.lower(): 5 * 10**18}
        self.usdt_balances = {}
        self.nonces = {}
        self.fail_on_send_call = 0
        self.send_calls = 0
        self.fail_rate_limit = False
        self.auto_topup_target = None

    async def get_block_number(self) -> int:
        if self.fail_rate_limit:
            self.fail_rate_limit = False
            raise NodeRealError("429 Rate Limit", code=429, retryable=True)
        return self.latest_block

    async def get_transaction_receipt(self, txid: str):
        return self.receipts.get(txid.lower())

    async def get_transaction_by_hash(self, txid: str):
        return self.txs.get(txid.lower())

    async def get_block_by_number(self, block_number: int, full_transactions: bool = False):
        return {"timestamp": hex(1760000000 + block_number)}

    async def get_balance(self, address: str) -> int:
        return self.bnb_balances.get(address.lower(), 0)

    async def get_erc20_balance(self, contract: str, owner: str) -> int:
        return self.usdt_balances.get(owner.lower(), 0)

    async def get_gas_price(self) -> int:
        return 1_000_000_000

    async def estimate_gas(self, tx_obj: dict) -> int:
        return 60_000

    async def get_transaction_count(self, address: str, block_tag: str = "pending") -> int:
        return self.nonces.get(address.lower(), 0)

    async def send_raw_transaction(self, raw_hex: str) -> str:
        self.send_calls += 1
        if self.fail_on_send_call and self.send_calls == self.fail_on_send_call:
            raise NodeRealError("Timeout during broadcast", retryable=True)
        if self.send_calls == 1 and self.auto_topup_target:
            self.bnb_balances[self.auto_topup_target] = (
                self.bnb_balances.get(self.auto_topup_target, 0) + 2 * 10**15
            )
        txid = "0x" + Web3.keccak(hexstr=raw_hex).hex().replace("0x", "").lower()
        self.receipts[txid] = {"status": "0x1", "blockNumber": hex(self.latest_block)}
        self.txs[txid] = {"hash": txid}
        return txid


class FakeScanner:
    def __init__(self):
        self.items = []

    async def scan_incoming(self, user_address: str, from_block: int, to_block: int):
        return list(self.items)


def _pad_addr(addr: str) -> str:
    return "0x" + addr.lower().replace("0x", "").rjust(64, "0")


@pytest.mark.asyncio
async def test_deposits_confirmations_dedup_and_purchases():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        db_path = tf.name
    try:
        cfg = make_test_config(db_path)
        db = Database(db_path)
        await db.init()
        await db.upsert_user(
            101, "ali", "علی رضایی", "09121234567", "0012345679", "تهران خیابان آزادی پلاک ۱۰", None
        )

        rpc = FakeRpc()
        scanner = FakeScanner()
        proc = DepositProcessor(cfg, db, rpc, scanner, FakeOracle(), cooldown_sec=0.0)

        w = await db.get_or_create_wallet(101, cfg.hd_seed, initial_block=950)
        user_addr = w["address"]
        sender = "0x2222222222222222222222222222222222222222"

        usdt_tx = "0x" + "a" * 64
        bnb_tx = "0x" + "b" * 64
        pending_tx = "0x" + "f" * 64
        fake_tx = "0x" + "c" * 64
        topup_tx = "0x" + "d" * 64

        await db.record_internal_transfer(
            1, "gas_topup", MASTER_ACCT.address, user_addr, 10**16, topup_tx, "confirmed"
        )

        rpc.receipts[usdt_tx] = {
            "status": "0x1",
            "blockNumber": hex(980),
            "from": sender,
            "logs": [{
                "address": REAL_USDT,
                "topics": [TRANSFER_TOPIC, _pad_addr(sender), _pad_addr(user_addr)],
                "data": hex(100 * 10**18),
                "logIndex": "0x0",
            }],
        }
        rpc.receipts[bnb_tx] = {"status": "0x1", "blockNumber": hex(981), "from": sender, "logs": []}
        rpc.txs[bnb_tx] = {"from": sender, "to": user_addr, "value": hex(5 * 10**17)}

        rpc.receipts[pending_tx] = {"status": "0x1", "blockNumber": hex(995), "from": sender, "logs": []}
        rpc.txs[pending_tx] = {"from": sender, "to": user_addr, "value": hex(10**17)}

        rpc.receipts[fake_tx] = {
            "status": "0x1",
            "blockNumber": hex(982),
            "from": sender,
            "logs": [{
                "address": FAKE_TOKEN,
                "topics": [TRANSFER_TOPIC, _pad_addr(sender), _pad_addr(user_addr)],
                "data": hex(500 * 10**18),
                "logIndex": "0x0",
            }],
        }
        rpc.receipts[topup_tx] = {"status": "0x1", "blockNumber": hex(983), "from": MASTER_ACCT.address, "logs": []}
        rpc.txs[topup_tx] = {"from": MASTER_ACCT.address, "to": user_addr, "value": hex(10**16)}

        scanner.items = [
            RawTransferCandidate(usdt_tx, "USDT", "20", sender, user_addr, 980),
            RawTransferCandidate(bnb_tx, "BNB", "external", sender, user_addr, 981),
            RawTransferCandidate(pending_tx, "BNB", "external", sender, user_addr, 995),
            RawTransferCandidate(fake_tx, "USDT", "20", sender, user_addr, 982),
            RawTransferCandidate(topup_tx, "BNB", "external", MASTER_ACCT.address, user_addr, 983),
        ]

        r1, r2 = await asyncio.gather(proc.process_user_deposits(101), proc.process_user_deposits(101))
        assert {"credited", "busy"} == {r1.state, r2.state}
        assert await db.get_user_usd_balance_micro(101) == 400_000_000

        w_after = await db.get_wallet(101)
        assert w_after["last_scanned_block"] < 995

        card_res = await db.purchase_card_from_balance(101, "ali", cfg.required_usdt_micro, 0)
        assert card_res["ok"] is True
        assert card_res["new_balance_micro"] == 300_000_000

        sims, _ = await db.get_sim_page("normal", 1, 1, "price_asc")
        sim_price_micro = int(Decimal(str(sims[0]["price_usdt"])) * Decimal("1000000"))
        sim_res = await db.purchase_sim_from_balance(101, "ali", sims[0]["id"], sim_price_micro)
        assert sim_res["ok"] is True
        assert sim_res["new_balance_micro"] == 300_000_000 - sim_price_micro
    finally:
        os.unlink(db_path)


@pytest.mark.asyncio
async def test_rate_limit_and_resumable_sweep_all_steps():
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        db_path = tf.name
    try:
        cfg = make_test_config(db_path)
        db = Database(db_path)
        await db.init()

        rpc = FakeRpc()
        scanner = FakeScanner()
        proc = DepositProcessor(cfg, db, rpc, scanner, FakeOracle(), cooldown_sec=0.0)
        w = await db.get_or_create_wallet(202, cfg.hd_seed, initial_block=950)
        user_addr = w["address"]

        rpc.fail_rate_limit = True
        assert (await proc.process_user_deposits(202)).state == "error"

        await db.credit_deposit_atomic(
            202, "USDT", 50 * 10**18, 50_000_000, "0x" + "e" * 64, 0, 980, 1760000100
        )
        rpc.usdt_balances[user_addr.lower()] = 50 * 10**18
        rpc.bnb_balances[user_addr.lower()] = 0
        rpc.auto_topup_target = user_addr.lower()

        sweeper = SweepManager(cfg, db, rpc, FakeOracle(), confirm_poll_sec=0.01, confirm_timeout_sec=1.0)

        # قطع عمدی روی مرحله ۲ (انتقال USDT: دومین ارسال تراکنش)
        rpc.fail_on_send_call = 2
        sweeps = await db.get_actionable_sweeps()
        assert await sweeper.run_single_sweep(sweeps[0]) is False

        sweeps = await db.get_actionable_sweeps()
        assert sweeps[0]["current_step"] == "sweep_usdt"

        # ادامه از همان مرحله تا تکمیل کامل
        rpc.fail_on_send_call = 0
        assert await sweeper.run_single_sweep(sweeps[0]) is True

        summary = await db.get_sweeps_summary()
        assert summary["completed"] == 1 and summary["failed"] == 0
    finally:
        os.unlink(db_path)