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


def _env_bool(key: str, default: bool) -> bool:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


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
    wallet_bep20: str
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
    tx_max_age_hours: int
    db_path: str


def load_config() -> Config:
    token = _env_str("BOT_TOKEN")
    if not token:
        raise ValueError("متغیر BOT_TOKEN در فایل .env تنظیم نشده است.")

    data_channel_id = _parse_chat_id(_env_str("DATA_CHANNEL_ID"))
    buyers_channel_id = _parse_chat_id(
        _env_str("BUYERS_CHANNEL_ID") or _env_str("ORDERS_CHANNEL_ID")
    )

    promo_total_slots = max(1, int(_env_str("PROMO_TOTAL_SLOTS", "10000")))
    promo_base_count = max(0, int(_env_str("PROMO_BASE_COUNT", "1500")))
    bc_hour, bc_minute = _parse_hhmm(_env_str("SCHEDULED_BROADCAST_TIME", "18:00"))

    return Config(
        bot_token=token,
        admin_ids=_parse_admin_ids(_env_str("ADMIN_IDS")),
        required_channel_id=_parse_chat_id(_env_str("REQUIRED_CHANNEL_ID")),
        required_channel_url=_env_str("REQUIRED_CHANNEL_URL"),
        data_channel_id=data_channel_id,
        buyers_channel_id=buyers_channel_id,
        support_username=_env_str("SUPPORT_USERNAME", "@DotOneSupport"),
        wallet_bep20=_env_str("WALLET_BEP20"),
        required_usdt=Decimal(_env_str("REQUIRED_USDT", "100")),
        bonus_min_usdt=Decimal(_env_str("BONUS_MIN_USDT", "150")),
        bonus_rate_percent=Decimal(_env_str("BONUS_RATE_PERCENT", "9")),
        bonus_deduct_base=_env_bool("BONUS_DEDUCT_BASE", True),
        promo_total_slots=promo_total_slots,
        promo_base_count=promo_base_count,
        scheduled_broadcast_enabled=_env_bool("SCHEDULED_BROADCAST_ENABLED", True),
        scheduled_broadcast_hour=bc_hour,
        scheduled_broadcast_minute=bc_minute,
        scheduled_broadcast_to_channel=_env_bool("SCHEDULED_BROADCAST_TO_CHANNEL", True),
        tx_max_age_hours=int(_env_str("TX_MAX_AGE_HOURS", "24")),
        db_path=_env_str("DB_PATH", "dotone.db"),
    )


config = load_config()