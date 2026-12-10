class WalletError(Exception):
    """Base class for wallet errors."""


class InsufficientFunds(WalletError):
    pass


class HoldNotFound(WalletError):
    pass
