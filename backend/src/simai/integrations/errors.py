"""Integration errors. Messages are safe to show: they never contain tokens."""


class IntegrationError(Exception):
    """Base class."""


class NotConfiguredError(IntegrationError):
    """The operator has not configured this provider (client id/secret, master key)."""


class NotConnectedError(IntegrationError):
    """The owner has not connected this provider."""


class ReauthRequiredError(IntegrationError):
    """The grant expired or was revoked: the owner must connect again."""


class IntegrationUnavailableError(IntegrationError):
    """A transient failure (network, provider error). Retrying later may work."""


class TokenRejectedError(IntegrationError):
    """The provider API rejected the access token (refresh and retry once)."""


class OAuthFlowError(IntegrationError):
    """The browser authorization flow failed. ``code`` is shown to the owner."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
