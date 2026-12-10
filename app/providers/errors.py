"""Provider failures suitable for handling without leaking upstream details."""


class ProviderError(Exception):
    """Base error for external provider failures."""

    def __init__(self, provider: str, message: str, *, retryable: bool = False):
        self.provider = provider
        self.retryable = retryable
        super().__init__(message)


class ProviderUnavailable(ProviderError):
    """Provider is not configured or could not be reached."""


class ProviderRateLimited(ProviderError):
    """Provider rejected a request due to rate limits."""


class ProviderTimeout(ProviderError):
    """Provider request exceeded its configured timeout."""


class ProviderResponseError(ProviderError):
    """Provider response could not be decoded or validated."""
