from decimal import Decimal
import logging
import time
import aiohttp

from bot.services.nodereal import NodeRealClient

logger = logging.getLogger(__name__)


class BnbPriceOracle:
    """دریافت نرخ لحظه‌ای BNB به دلار (واحد صحیح میکرو‌دلار: 1 USD = 1_000_000)."""

    def __init__(self, nodereal: NodeRealClient, cache_ttl_sec: int = 60) -> None:
        self.nodereal = nodereal
        self.cache_ttl_sec = cache_ttl_sec
        self._cached_price_micro: int | None = None
        self._cached_at: float = 0.0
        self._cached_source: str = ""

    async def get_bnb_usd_micro(self, force_refresh: bool = False) -> tuple[int, str]:
        now = time.monotonic()
        if not force_refresh and self._cached_price_micro and (now - self._cached_at) < self.cache_ttl_sec:
            return self._cached_price_micro, self._cached_source

        if self.nodereal.network == "bsc-mainnet":
            try:
                chainlink_price = await self.nodereal.get_chainlink_bnb_usd_micro()
                if chainlink_price and chainlink_price > 10_000_000:
                    self._cached_price_micro = chainlink_price
                    self._cached_at = now
                    self._cached_source = "Chainlink BSC"
                    return chainlink_price, self._cached_source
            except Exception as exc:
                logger.warning("خطا در خواندن قیمت BNB از Chainlink: %s", exc)

        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            try:
                async with session.get("https://data-api.binance.vision/api/v3/ticker/price?symbol=BNBUSDT") as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        price_dec = Decimal(str(data["price"]))
                        price_micro = int((price_dec * Decimal("1000000")).to_integral_value())
                        if price_micro > 10_000_000:
                            self._cached_price_micro = price_micro
                            self._cached_at = now
                            self._cached_source = "Binance Data API"
                            return price_micro, self._cached_source
            except Exception as exc:
                logger.warning("خطا در خواندن قیمت BNB از Binance Data API: %s", exc)

            try:
                async with session.get(
                    "https://api.coingecko.com/api/v3/simple/price?ids=binancecoin&vs_currencies=usd"
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        price_dec = Decimal(str(data["binancecoin"]["usd"]))
                        price_micro = int((price_dec * Decimal("1000000")).to_integral_value())
                        if price_micro > 10_000_000:
                            self._cached_price_micro = price_micro
                            self._cached_at = now
                            self._cached_source = "CoinGecko"
                            return price_micro, self._cached_source
            except Exception as exc:
                logger.warning("خطا در خواندن قیمت BNB از CoinGecko: %s", exc)

        if self._cached_price_micro:
            return self._cached_price_micro, f"{self._cached_source} (cached)"

        raise RuntimeError("امکان دریافت قیمت لحظه‌ای BNB از هیچ منبعی برقرار نشد.")


def wei_to_usd_micro(amount_wei: int, token: str, bnb_price_usd_micro: int | None = None) -> int:
    """تبدیل دقیق صحیح Wei (18 اعشار) به میکرو‌دلار (6 اعشار) بدون float."""
    if token == "USDT":
        return amount_wei // 10**12
    if token == "BNB":
        if not bnb_price_usd_micro or bnb_price_usd_micro <= 0:
            raise ValueError("قیمت BNB برای تبدیل به دلار در دسترس نیست.")
        return (amount_wei * bnb_price_usd_micro) // 10**18
    raise ValueError(f"توکن نامعتبر: {token}")


def usd_to_bnb_wei(usd_amount: Decimal, bnb_price_usd_micro: int) -> int:
    """محاسبه مقدار دقیق Wei از BNB معادل مبلغ دلاری بدون float."""
    usd_micro = int((usd_amount * Decimal("1000000")).to_integral_value())
    return (usd_micro * 10**18) // bnb_price_usd_micro


def format_usd_micro(usd_micro: int) -> str:
    sign = "-" if usd_micro < 0 else ""
    abs_val = abs(usd_micro)
    dollars = abs_val // 1_000_000
    cents = (abs_val % 1_000_000) // 10_000
    return f"{sign}{dollars:,}.{cents:02d}"


def format_wei(amount_wei: int, decimals: int = 18, precision: int = 4) -> str:
    factor = 10**decimals
    whole = amount_wei // factor
    frac = amount_wei % factor
    frac_str = f"{frac:0{decimals}d}"[:precision].rstrip("0")
    return f"{whole:,}.{frac_str}" if frac_str else f"{whole:,}"