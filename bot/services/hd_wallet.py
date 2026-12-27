from eth_account import Account
from eth_account.signers.local import LocalAccount
from web3 import Web3

Account.enable_unaudited_hdwallet_features()


def derivation_path(index: int) -> str:
    if index < 0:
        raise ValueError("ایندکس اشتقاق کیف پول نمی‌تواند منفی باشد.")
    return f"m/44'/60'/0'/0/{index}"


def derive_user_address(hd_seed: str, index: int) -> str:
    """تولید آدرس دائمی checksummed از روی HD_SEED بدون ذخیره کلید خصوصی."""
    acct = Account.from_mnemonic(hd_seed, account_path=derivation_path(index))
    return Web3.to_checksum_address(acct.address)


def derive_user_signer(hd_seed: str, index: int) -> LocalAccount:
    """تولید امضاکننده موقت فقط در حافظه رم هنگام اجرای تجمیع (Sweep)."""
    return Account.from_mnemonic(hd_seed, account_path=derivation_path(index))