"""Bounded model-request recovery with durable reservations for unknown usage."""
from time import sleep
from types import SimpleNamespace
from uuid import uuid4

from benchmark.p0_meter import BatchStopped, usage_fields
from core.client import LLMCallError


def transient_failure(exc):
    cause = exc.cause if isinstance(exc, LLMCallError) and exc.cause is not None else exc
    status = getattr(cause, "status_code", getattr(cause, "code", None))
    if type(status) is not int:
        status = None
    if isinstance(exc, LLMCallError):
        retryable = exc.retryable
    else:
        retryable = (status in {408, 409, 429} or status is not None and status >= 500
                     or type(exc).__name__ in {"APITimeoutError", "APIConnectionError", "TimeoutError"})
    return retryable, type(cause).__name__, status


class BoundedRecoveryProvider:
    """Retry inference only; tool execution and task restarts remain outside this class."""

    def __init__(self, client, budget, *, max_attempts=2, backoff=sleep):
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError("max_attempts must be between one and three")
        if getattr(client, "max_retries", None) != 0:
            raise ValueError("SDK retries must be disabled for per-attempt accounting")
        if str(getattr(client, "base_url", "")).rstrip("/") != "https://api.deepseek.com":
            raise ValueError("Retry reservation is limited to the official DeepSeek endpoint")
        self.client = client
        self.budget = budget
        self.max_attempts = max_attempts
        self.backoff = backoff
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **kwargs):
        if kwargs.get("model") != "deepseek-flash":
            raise ValueError("Retry reservation is limited to deepseek-flash")
        group_id = uuid4().hex
        for attempt in range(1, self.max_attempts + 1):
            key = uuid4().hex
            self.budget.reserve(key)
            try:
                response = self.client.chat.completions.create(**kwargs)
            except Exception as exc:
                retryable, error_type, status_code = transient_failure(exc)
                if not retryable:
                    raise
                self.budget.retain_failed_attempt(key, group_id=group_id, attempt=attempt,
                                                  error_type=error_type, status_code=status_code)
                if attempt == self.max_attempts:
                    raise
                self.backoff(min(2 ** (attempt - 1), 4))
                continue
            _, tokens = usage_fields(response)
            if tokens is None:
                raise BatchStopped("Provider returned no usable usage; preserve unresolved reservation")
            self.budget.settle(key, tokens)
            return response
        raise AssertionError("Bounded retry loop exhausted unexpectedly")
