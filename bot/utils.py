import html
import re

PERSIAN_ARABIC_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

# کدهای ملی تستی و ساختگی پرکاربرد که به‌طور اتفاقی از الگوریتم Mod-11 عبور می‌کنند
FAKE_NATIONAL_IDS = {
    "0123456789",
    "1234567891",
    "9876543210",
    "0012345678",
    "1122334455",
}


def esc(text: str | None) -> str:
    return html.escape(text or "")


def normalize_digits(text: str) -> str:
    return text.translate(PERSIAN_ARABIC_DIGITS).strip()


def validate_full_name(raw: str) -> str | None:
    cleaned = re.sub(r"\s+", " ", raw.strip())
    if len(cleaned) < 5 or len(cleaned) > 80:
        return None
    if len(cleaned.split(" ")) < 2:
        return None
    if re.search(r"[\d@#$%^&*_=+<>/\\|~`]", normalize_digits(cleaned)):
        return None
    return cleaned


def normalize_iran_phone(raw: str) -> str | None:
    digits = re.sub(r"[\s\-()+]", "", normalize_digits(raw))
    match = re.fullmatch(r"(?:0098|98|0)?(9\d{9})", digits)
    if not match:
        return None
    return "0" + match.group(1)


def validate_iran_national_id(raw: str) -> str | None:
    code = re.sub(r"[\s\-]", "", normalize_digits(raw))
    if not re.fullmatch(r"\d{10}", code):
        return None
    if code in FAKE_NATIONAL_IDS:
        return None
    # رد کردن ارقام کاملاً یکسان یا تکرار غیرطبیعی ۷ رقم پشت‌سرهم
    if len(set(code)) == 1 or re.search(r"(\d)\1{6,}", code):
        return None
    # پیش‌شماره شهر 000 و سریال 000000 در کد ملی ایران معتبر نیستند
    if code.startswith("000") or code[3:9] == "000000":
        return None
    # رد کردن دنباله‌های عددی صعودی یا نزولی
    if code[:9] in "0123456789012345678" or code[:9] in "9876543210987654321":
        return None

    total = sum(int(code[i]) * (10 - i) for i in range(9))
    rem = total % 11
    check = int(code[9])
    is_valid = (rem < 2 and check == rem) or (rem >= 2 and check == 11 - rem)
    return code if is_valid else None


def validate_iran_postal_code(raw: str) -> str | None:
    code = re.sub(r"[\s\-]", "", normalize_digits(raw))
    if not re.fullmatch(r"\d{10}", code):
        return None
    return code


def extract_tx_hash(raw: str, network: str = "BEP20") -> str | None:
    text = raw.strip()
    match = re.search(r"(?<![0-9a-fA-F])(?:0x)?([0-9a-fA-F]{64})(?![0-9a-fA-F])", text)
    if not match:
        return None
    if network == "TRC20":
        return match.group(1).lower()
    return "0x" + match.group(1).lower()