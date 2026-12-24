import os
from dataclasses import dataclass
from decimal import Decimal
from dotenv import load_dotenv

load_dotenv()


def _env_str(key: str, default: str = "") -> str:
    val = os.getenv(key)
    if val is None or not val.strip():
        return default
    return val.strip()


def _parse_admin_ids(raw: str) -> set[int]:
    result: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            result.add(int(part))
    return result


def _parse_chat_id(raw: str) -> int | str:
    val = raw.strip()
    if not val:
        return ""
    if (val.startswith("-") and val[1:].isdigit()) or val.isdigit():
        return int(val)
    return val


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: set[int]
    required_channel_id: int | str
    required_channel_url: str
    data_channel_id: int | str
    orders_channel_id: int | str
    support_username: str
    wallets: dict[str, str]
    trongrid_api_key: str
    required_usdt: Decimal
    tx_max_age_hours: int
    db_path: str


def load_config() -> Config:
    token = _env_str("BOT_TOKEN")
    if not token:
        raise ValueError("متغیر BOT_TOKEN در فایل .env تنظیم نشده است.")

    wallets: dict[str, str] = {}
    for net, env_key in (
        ("TRC20", "WALLET_TRC20"),
        ("BEP20", "WALLET_BEP20"),
        ("POLYGON", "WALLET_POLYGON"),
    ):
        addr = _env_str(env_key)
        if addr:
            wallets[net] = addr

    data_channel_id = _parse_chat_id(_env_str("DATA_CHANNEL_ID"))
    orders_channel_id = _parse_chat_id(_env_str("ORDERS_CHANNEL_ID")) or data_channel_id

    return Config(
        bot_token=token,
        admin_ids=_parse_admin_ids(_env_str("ADMIN_IDS")),
        required_channel_id=_parse_chat_id(_env_str("REQUIRED_CHANNEL_ID")),
        required_channel_url=_env_str("REQUIRED_CHANNEL_URL"),
        data_channel_id=data_channel_id,
        orders_channel_id=orders_channel_id,
        support_username=_env_str("SUPPORT_USERNAME", "@DotOneSupport"),
        wallets=wallets,
        trongrid_api_key=_env_str("TRONGRID_API_KEY"),
        required_usdt=Decimal(_env_str("REQUIRED_USDT", "100")),
        tx_max_age_hours=int(_env_str("TX_MAX_AGE_HOURS", "24")),
        db_path=_env_str("DB_PATH", "dotone.db"),
    )


config = load_config()