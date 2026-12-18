class WalletError(Exception):
    """Base class for wallet errors."""


class WalletNotFound(WalletError):
    pass


class InsufficientFunds(WalletError):
    pass


class HoldNotFound(WalletError):
    pass
