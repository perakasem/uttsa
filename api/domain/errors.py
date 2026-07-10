"""Domain errors."""


class CurrencyMismatch(Exception):
    """Raised on any operation mixing two currencies. There is no conversion path."""
