"""Gateway error taxonomy. ``retryable`` drives the gateway's retry and fallback logic."""


class ModelError(Exception):
    kind = "model_error"
    retryable = False
    # True when trying the next model in the route may help.
    try_fallback = True


class ProviderUnavailableError(ModelError):
    kind = "provider_unavailable"
    retryable = True


class ProviderTimeoutError(ModelError):
    kind = "timeout"
    retryable = True


class ProviderRateLimitError(ModelError):
    kind = "rate_limited"
    retryable = True


class ProviderAuthError(ModelError):
    kind = "auth_failed"


class ProviderRequestError(ModelError):
    kind = "invalid_request"


class NoEligibleModelError(ModelError):
    """No model in the route is configured, capable and allowed for this request."""

    kind = "no_model_available"
    try_fallback = False


class BudgetExhaustedError(ModelError):
    """The remaining cost budget cannot pay for a useful response."""

    kind = "budget_exceeded"
    try_fallback = False
