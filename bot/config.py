import os
from dataclasses import dataclass
from decimal import Decimal
from dotenv import load_dotenv
from eth_account import Account
from mnemonic import Mnemonic
from web3 import Web3

load_dotenv()


def _env_str(key: str, default: str = "") -> str:
    val = os.getenv(key)
    if val is None or not val.strip():
        return default
    return val.strip()


def _env_bool(key: str, default: bool) -> bool:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_admin_ids(raw: str) -> set[int]:
    return {int(p.strip()) for p in raw.split(",") if p.strip().isdigit()}


def _parse_chat_id(raw: str) -> int | str:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith("-") and val[1:].isdigit()) or val.isdigit():
        return int(val)
    return val


def _parse_hhmm(raw: str, default_hour: int = 18, default_minute: int = 0) -> tuple[int, int]:
    parts = raw.strip().split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        hour, minute = int(parts[0]), int(parts[1])
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    return default_hour, default_minute


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: set[int]
    required_channel_id: int | str
    required_channel_url: str
    data_channel_id: int | str
    buyers_channel_id: int | str
    support_username: str

    # NodeReal & BSC deposit system
    nodereal_api_key: str
    bsc_network: str
    hd_seed: str
    master_wallet_address: str
    master_wallet_private_key: str
    usdt_contract: str
    gas_topup_usd: Decimal
    min_confirmations: int
    min_deposit_usd_micro: int
    low_master_bnb_wei: int

    # Business rules
    required_usdt: Decimal
    bonus_min_usdt: Decimal
    bonus_rate_percent: Decimal
    bonus_deduct_base: bool
    promo_total_slots: int
    promo_base_count: int
    scheduled_broadcast_enabled: bool
    scheduled_broadcast_hour: int
    scheduled_broadcast_minute: int
    scheduled_broadcast_to_channel: bool
    db_path: str

    @property
    def rpc_url(self) -> str:
        first_key = self.nodereal_api_key.split(",")[0].strip()
        return f"https://{self.bsc_network}.nodereal.io/v1/{first_key}"

    @property
    def chain_id(self) -> int:
        return 56 if self.bsc_network == "bsc-mainnet" else 97

    @property
    def explorer_tx_base(self) -> str:
        if self.bsc_network == "bsc-mainnet":
            return "https://bscscan.com/tx/"
        return "https://testnet.bscscan.com/tx/"

    @property
    def is_testnet(self) -> bool:
        return self.bsc_network == "bsc-testnet"

    @property
    def required_usdt_micro(self) -> int:
        return int((self.required_usdt * Decimal("1000000")).to_integral_value())

    @property
    def bonus_min_usdt_micro(self) -> int:
        return int((self.bonus_min_usdt * Decimal("1000000")).to_integral_value())


def validate_deposit_config(cfg: Config) -> None:
    """اعتبارسنجی کامل متغیرهای حیاتی در لحظه شروع سرویس بدون افشای کلیدها."""
    if not cfg.bot_token:
        raise ValueError("متغیر BOT_TOKEN در فایل .env تنظیم نشده است.")

    if not cfg.nodereal_api_key:
        raise ValueError("متغیر NODEREAL_API_KEY در فایل .env تنظیم نشده است.")

    if cfg.bsc_network not in {"bsc-mainnet", "bsc-testnet"}:
        raise ValueError("متغیر BSC_NETWORK باید یکی از مقادیر bsc-mainnet یا bsc-testnet باشد.")

    if not cfg.hd_seed or not Mnemonic("english").check(cfg.hd_seed):
        raise ValueError("متغیر HD_SEED در .env خالی یا نامعتبر است (عبارت بازیابی انگلیسی BIP-39 لازم است).")

    if not cfg.master_wallet_address or not Web3.is_address(cfg.master_wallet_address):
        raise ValueError("متغیر MASTER_WALLET_ADDRESS نامعتبر است.")

    if not cfg.master_wallet_private_key:
        raise ValueError("متغیر MASTER_WALLET_PRIVATE_KEY در .env تنظیم نشده است.")

    try:
        derived_master = Account.from_key(cfg.master_wallet_private_key).address
    except Exception as exc:
        raise ValueError("فرمت MASTER_WALLET_PRIVATE_KEY نامعتبر است.") from exc

    if derived_master.lower() != cfg.master_wallet_address.lower():
        raise ValueError("کلید خصوصی MASTER_WALLET_PRIVATE_KEY با آدرس MASTER_WALLET_ADDRESS مطابقت ندارد.")

    if not cfg.usdt_contract or not Web3.is_address(cfg.usdt_contract):
        raise ValueError("آدرس قرارداد USDT_CONTRACT نامعتبر است.")

    if cfg.gas_topup_usd <= 0:
        raise ValueError("مقدار GAS_TOPUP_USD باید بزرگ‌تر از صفر باشد.")

    if cfg.min_confirmations < 1:
        raise ValueError("مقدار MIN_CONFIRMATIONS باید حداقل 1 باشد.")


def load_config(validate_blockchain: bool = False) -> Config:
    master_addr = _env_str("MASTER_WALLET_ADDRESS")
    if master_addr and Web3.is_address(master_addr):
        master_addr = Web3.to_checksum_address(master_addr)

    usdt_addr = _env_str("USDT_CONTRACT", "0x55d398326f99059fF775485246999027B3197955")
    if usdt_addr and Web3.is_address(usdt_addr):
        usdt_addr = Web3.to_checksum_address(usdt_addr)

    min_dep_usd = Decimal(_env_str("MIN_DEPOSIT_USD", "0.50"))
    low_bnb = Decimal(_env_str("LOW_MASTER_BNB_ALERT", "0.02"))
    bc_hour, bc_minute = _parse_hhmm(_env_str("SCHEDULED_BROADCAST_TIME", "18:00"))

    cfg = Config(
        bot_token=_env_str("BOT_TOKEN"),
        admin_ids=_parse_admin_ids(_env_str("ADMIN_IDS")),
        required_channel_id=_parse_chat_id(_env_str("REQUIRED_CHANNEL_ID")),
        required_channel_url=_env_str("REQUIRED_CHANNEL_URL"),
        data_channel_id=_parse_chat_id(_env_str("DATA_CHANNEL_ID")),
        buyers_channel_id=_parse_chat_id(_env_str("BUYERS_CHANNEL_ID") or _env_str("ORDERS_CHANNEL_ID")),
        support_username=_env_str("SUPPORT_USERNAME", "@DotOneSupport"),
        nodereal_api_key=_env_str("NODEREAL_API_KEYS") or _env_str("NODEREAL_API_KEY"),
        bsc_network=_env_str("BSC_NETWORK", "bsc-mainnet"),
        hd_seed=_env_str("HD_SEED"),
        master_wallet_address=master_addr,
        master_wallet_private_key=_env_str("MASTER_WALLET_PRIVATE_KEY"),
        usdt_contract=usdt_addr,
        gas_topup_usd=Decimal(_env_str("GAS_TOPUP_USD", "1")),
        min_confirmations=int(_env_str("MIN_CONFIRMATIONS", "15")),
        min_deposit_usd_micro=int((min_dep_usd * Decimal("1000000")).to_integral_value()),
        low_master_bnb_wei=int((low_bnb * Decimal("1000000000000000000")).to_integral_value()),
        required_usdt=Decimal(_env_str("REQUIRED_USDT", "100")),
        bonus_min_usdt=Decimal(_env_str("BONUS_MIN_USDT", "150")),
        bonus_rate_percent=Decimal(_env_str("BONUS_RATE_PERCENT", "9")),
        bonus_deduct_base=_env_bool("BONUS_DEDUCT_BASE", True),
        promo_total_slots=max(1, int(_env_str("PROMO_TOTAL_SLOTS", "10000"))),
        promo_base_count=max(0, int(_env_str("PROMO_BASE_COUNT", "5000"))),
        scheduled_broadcast_enabled=_env_bool("SCHEDULED_BROADCAST_ENABLED", True),
        scheduled_broadcast_hour=bc_hour,
        scheduled_broadcast_minute=bc_minute,
        scheduled_broadcast_to_channel=_env_bool("SCHEDULED_BROADCAST_TO_CHANNEL", True),
        db_path=_env_str("DB_PATH", "dotone.db"),
    )

    if validate_blockchain:
        validate_deposit_config(cfg)
    return cfg


config = load_config(validate_blockchain=False)