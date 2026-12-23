import os
from dataclasses import dataclass
from decimal import Decimal
from dotenv import load_dotenv

load_dotenv()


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
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise ValueError("متغیر BOT_TOKEN در فایل .env تنظیم نشده است.")

    wallets: dict[str, str] = {}
    for net, env_key in (
        ("TRC20", "WALLET_TRC20"),
        ("BEP20", "WALLET_BEP20"),
        ("POLYGON", "WALLET_POLYGON"),
    ):
        addr = os.getenv(env_key, "").strip()
        if addr:
            wallets[net] = addr

    data_channel_id = _parse_chat_id(os.getenv("DATA_CHANNEL_ID", ""))
    orders_channel_id = _parse_chat_id(os.getenv("ORDERS_CHANNEL_ID", "")) or data_channel_id

    return Config(
        bot_token=token,
        admin_ids=_parse_admin_ids(os.getenv("ADMIN_IDS", "")),
        required_channel_id=_parse_chat_id(os.getenv("REQUIRED_CHANNEL_ID", "")),
        required_channel_url=os.getenv("REQUIRED_CHANNEL_URL", "").strip(),
        data_channel_id=data_channel_id,
        orders_channel_id=orders_channel_id,
        support_username=os.getenv("SUPPORT_USERNAME", "@DotOneSupport").strip(),
        wallets=wallets,
        trongrid_api_key=os.getenv("TRONGRID_API_KEY", "").strip(),
        required_usdt=Decimal(os.getenv("REQUIRED_USDT", "100")),
        tx_max_age_hours=int(os.getenv("TX_MAX_AGE_HOURS", "24")),
        db_path=os.getenv("DB_PATH", "dotone.db").strip(),
    )


config = load_config()
