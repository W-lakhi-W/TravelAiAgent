"""Provider failures suitable for handling without leaking upstream details."""


class ProviderError(Exception):
    """Base error for external provider failures."""

    def __init__(self, provider: str, message: str, *, retryable: bool = False):
        self.provider = provider
        self.retryable = retryable
        super().__init__(message)


class ProviderUnavailable(ProviderError):
    """Provider is not configured or could not be reached."""


class ProviderConfigurationError(ProviderError):
    """Provider selection or required configuration is invalid."""


class ProviderAuthenticationError(ProviderError):
    """Provider rejected configured credentials."""


class ProviderValidationError(ProviderError):
    """Application input is invalid for a provider operation."""


class ProviderNotFoundError(ProviderError):
    """Provider reports that a requested resource does not exist."""


class ProviderOfferExpired(ProviderError):
    """Provider reports that a searched offer expired or became stale."""


class ProviderOutcomeUnknown(ProviderError):
    """A mutating provider operation returned an ambiguous or malformed response."""


class ProviderRateLimited(ProviderError):
    """Provider rejected a request due to rate limits."""


class ProviderTimeout(ProviderError):
    """Provider request exceeded its configured timeout."""


class ProviderResponseError(ProviderError):
    """Provider response could not be decoded or validated."""


# Explicitly named aliases for callers that prefer the ``...Error`` convention.
ProviderRateLimitError = ProviderRateLimited
ProviderTimeoutError = ProviderTimeout
ProviderUnavailableError = ProviderUnavailable
