import random

SIM_PREFIX = "0999772"
VIP_LABEL = "💎 VIP++"
NORMAL_LABEL = "📱 اعتباری معمولی"

# ۱۰۰ شماره رند VIP++ با (۴ رقم آخر، قیمت به دلار، امتیاز رندی و کیفیت از ۱۰۰)
VIP_CATALOG: list[tuple[str, int, int]] = [
    ("7777", 10000, 100),
    ("0000", 9500, 99),
    ("9999", 9200, 98),
    ("8888", 8800, 97),
    ("1111", 8500, 96),
    ("2222", 8200, 96),
    ("5555", 7800, 95),
    ("6666", 7400, 94),
    ("3333", 7000, 94),
    ("4444", 6600, 93),
    ("7772", 6000, 98),
    ("7770", 5500, 95),
    ("1234", 5400, 96),
    ("7779", 5200, 93),
    ("0007", 5000, 94),
    ("4321", 4900, 93),
    ("0001", 4800, 92),
    ("0009", 4600, 91),
    ("0123", 4500, 92),
    ("9990", 4400, 91),
    ("6789", 4300, 90),
    ("8880", 4200, 90),
    ("5678", 4100, 89),
    ("1110", 4000, 89),
    ("9876", 3900, 89),
    ("2220", 3800, 88),
    ("2345", 3600, 88),
    ("3456", 3400, 87),
    ("0777", 3200, 91),
    ("2777", 3000, 92),
    ("7000", 2750, 90),
    ("7722", 2700, 93),
    ("1000", 2650, 89),
    ("7272", 2600, 91),
    ("9000", 2550, 88),
    ("2000", 2450, 87),
    ("2727", 2400, 88),
    ("5000", 2350, 86),
    ("7700", 2300, 89),
    ("8000", 2250, 85),
    ("9900", 2200, 86),
    ("3000", 2150, 84),
    ("8800", 2100, 85),
    ("4000", 2050, 83),
    ("1100", 2000, 84),
    ("6000", 1950, 82),
    ("2200", 1900, 83),
    ("5500", 1850, 82),
    ("7070", 1800, 85),
    ("9090", 1750, 84),
    ("8080", 1700, 83),
    ("1010", 1650, 83),
    ("2020", 1600, 82),
    ("5050", 1500, 81),
    ("1212", 1450, 81),
    ("7007", 1380, 86),
    ("7227", 1350, 87),
    ("9009", 1320, 84),
    ("8008", 1280, 83),
    ("1001", 1250, 82),
    ("2002", 1220, 81),
    ("5005", 1180, 80),
    ("7711", 1150, 82),
    ("7788", 1120, 82),
    ("7799", 1100, 83),
    ("1122", 1080, 81),
    ("2233", 1050, 80),
    ("3344", 1020, 79),
    ("4455", 990, 78),
    ("5566", 970, 78),
    ("6677", 950, 77),
    ("8899", 930, 77),
    ("9988", 910, 76),
    ("3030", 890, 76),
    ("4040", 870, 75),
    ("6060", 850, 75),
    ("3003", 840, 76),
    ("4004", 830, 75),
    ("6006", 820, 75),
    ("1221", 800, 74),
    ("7720", 780, 84),
    ("7721", 760, 83),
    ("7727", 750, 85),
    ("7729", 740, 82),
    ("0772", 720, 81),
    ("2772", 700, 83),
    ("2112", 680, 73),
    ("3113", 660, 72),
    ("5115", 650, 72),
    ("7117", 640, 74),
    ("9119", 620, 73),
    ("2525", 600, 71),
    ("1313", 590, 70),
    ("1414", 580, 69),
    ("1515", 570, 69),
    ("2424", 560, 68),
    ("7500", 550, 70),
    ("8500", 540, 68),
    ("2500", 520, 67),
    ("1500", 500, 65),
]

_VIP_SUFFIX_SET = {item[0] for item in VIP_CATALOG}


def format_sim_number(phone_number: str) -> str:
    """نمایش خوانا: 09997727777 -> 0999-772-7777"""
    digits = phone_number.strip()
    if len(digits) == 11:
        return f"{digits[:4]}-{digits[4:7]}-{digits[7:]}"
    return digits


def _is_rond_like(s: str) -> bool:
    if s in _VIP_SUFFIX_SET:
        return True
    if len(set(s)) <= 2:
        return True
    if s.endswith("00") or s.startswith("00"):
        return True
    if (s[0] == s[1] and s[2] == s[3]) or (s[0] == s[2] and s[1] == s[3]) or (s[0] == s[3] and s[1] == s[2]):
        return True
    if s in "0123456789" or s in "9876543210":
        return True
    if s[:3] in "0123456789" or s[1:] in "0123456789":
        return True
    if s[:3] in "9876543210" or s[1:] in "9876543210":
        return True
    return False


def _price_and_score_normal(s: str) -> tuple[int, int]:
    price_raw = 20
    quality = 15

    if s.endswith("0"):
        price_raw += 65
        quality += 14
    elif s.endswith("5"):
        price_raw += 35
        quality += 9

    if "77" in s or "72" in s:
        price_raw += 50
        quality += 16
    elif s[0] in ("7", "9"):
        price_raw += 20
        quality += 5

    if s[0] == s[1] or s[1] == s[2] or s[2] == s[3]:
        price_raw += 45
        quality += 12
    elif len(set(s)) == 3:
        price_raw += 25
        quality += 7

    if "0" in s[:3]:
        price_raw += 10
        quality += 3

    price_raw += (sum(int(ch) for ch in s) % 5) * 5
    price = max(20, min(200, round(price_raw / 5) * 5))
    rond_score = max(10, min(59, quality))
    return int(price), int(rond_score)


def build_sim_catalog() -> list[dict]:
    """ساخت ۲۰۰ سیم‌کارت (۱۰۰ عدد VIP++ و ۱۰۰ عدد اعتباری معمولی) بدون تکرار."""
    catalog: list[dict] = []

    for suffix, price, rond_score in VIP_CATALOG:
        catalog.append(
            {
                "phone_number": f"{SIM_PREFIX}{suffix}",
                "suffix": suffix,
                "category": "rond",
                "tier_label": VIP_LABEL,
                "price_usdt": float(price),
                "rond_score": int(rond_score),
            }
        )

    high_bucket: list[tuple[str, int, int]] = []
    mid_bucket: list[tuple[str, int, int]] = []
    low_bucket: list[tuple[str, int, int]] = []

    for num in range(10000):
        suffix = f"{num:04d}"
        if _is_rond_like(suffix):
            continue
        price, rond_score = _price_and_score_normal(suffix)
        item = (suffix, price, rond_score)
        if price >= 140:
            high_bucket.append(item)
        elif price >= 75:
            mid_bucket.append(item)
        else:
            low_bucket.append(item)

    rng = random.Random(7722026)
    rng.shuffle(high_bucket)
    rng.shuffle(mid_bucket)
    rng.shuffle(low_bucket)

    selected_normal = high_bucket[:20] + mid_bucket[:35] + low_bucket[:45]
    if len(selected_normal) < 100:
        used = {x[0] for x in selected_normal}
        extras = [x for x in (high_bucket + mid_bucket + low_bucket) if x[0] not in used]
        selected_normal.extend(extras[: 100 - len(selected_normal)])

    selected_normal.sort(key=lambda x: (-x[1], -x[2], x[0]))

    for suffix, price, rond_score in selected_normal[:100]:
        catalog.append(
            {
                "phone_number": f"{SIM_PREFIX}{suffix}",
                "suffix": suffix,
                "category": "normal",
                "tier_label": NORMAL_LABEL,
                "price_usdt": float(price),
                "rond_score": int(rond_score),
            }
        )

    return catalog