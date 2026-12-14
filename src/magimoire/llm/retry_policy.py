"""Provider-owned request-retry policy validation and defaults."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from magimoire.agent.cancellation import MAX_TIMER_DELAY_MS
from magimoire.llm.error import EMPTY_RESPONSE_CODE
from magimoire.llm.values import is_safe_integer

DEFAULT_MAX_RETRIES = 5
DEFAULT_INITIAL_DELAY_MS = 500
DEFAULT_MAX_DELAY_MS = 10_000
DEFAULT_JITTER_RATIO = 0.1
DEFAULT_RETRYABLE_CODES: tuple[str, ...] = (
    EMPTY_RESPONSE_CODE,
    "RATE_LIMIT",
    "SERVER",
    "TIMEOUT",
    "TRANSPORT",
)

_FLATTENED_BACKOFF_KEYS = frozenset({"initialDelayMs", "maxDelayMs", "jitterRatio"})
_NORMAL_POLICY_KEYS = frozenset(
    {"mode", "maxRetries", "retryableCodes", "backoff"} | _FLATTENED_BACKOFF_KEYS
)
_ALWAYS_POLICY_KEYS = frozenset(
    {"mode", "maxRetries", "retryableCodes", "backoff"} | _FLATTENED_BACKOFF_KEYS
)
_BACKOFF_KEYS = _FLATTENED_BACKOFF_KEYS


class BackoffConfig(TypedDict, total=False):
    """Exponential backoff configuration accepted by provider retry policies."""

    initialDelayMs: float
    maxDelayMs: float
    jitterRatio: float


class NormalRetryPolicyConfig(TypedDict, total=False):
    """Bounded transient retry configuration."""

    mode: Literal["normal"]
    maxRetries: int
    retryableCodes: Sequence[str]
    backoff: BackoffConfig


class AlwaysRetryPolicyConfig(TypedDict, total=False):
    """Unbounded retry configuration for every model failure."""

    mode: Literal["always"]
    backoff: BackoffConfig


@dataclass(frozen=True)
class RetryPolicy:
    """One resolved provider retry policy (typed form of the wire dict).

    ``max_retries`` and ``retryable_codes`` are set only in ``normal`` mode;
    ``always`` mode retries every failure. Serialize with :meth:`to_wire`
    at event/host edges — the wire shape is the historical flattened dict
    (backoff fields at top level, not nested).
    """

    mode: Literal["normal", "always"]
    max_retries: int | None
    retryable_codes: tuple[str, ...] | None
    initial_delay_ms: float
    max_delay_ms: float
    jitter_ratio: float

    def to_wire(self) -> dict[str, Any]:
        """Return the flattened wire dict for this policy."""
        wire: dict[str, Any] = {"mode": self.mode}
        if self.mode == "normal":
            wire["maxRetries"] = self.max_retries
            wire["retryableCodes"] = list(self.retryable_codes or ())
        wire["initialDelayMs"] = self.initial_delay_ms
        wire["maxDelayMs"] = self.max_delay_ms
        wire["jitterRatio"] = self.jitter_ratio
        return wire


ResolvedRetryPolicy = RetryPolicy

RetryPolicyConfig = (
    NormalRetryPolicyConfig | AlwaysRetryPolicyConfig | Mapping[str, Any]
)


def _validate_keys(
    mapping: Mapping[str, Any], allowed: frozenset[str], path: str
) -> None:
    for key in mapping:
        if key not in allowed:
            raise ValueError(f'{path}: unknown key "{key}"')


def _is_finite_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _resolve_backoff(config: Any, path: str) -> tuple[float, float, float]:
    """Resolve backoff fields from nested ``backoff`` and/or flattened keys.

    ``to_wire()`` emits flattened top-level delay keys, so the resolver
    accepts that shape back (round-trip); a nested ``backoff`` mapping
    wins over flattened siblings for the same field.
    """
    flattened: dict[str, Any] = {}
    nested: Mapping[str, Any] = {}
    if config is not None:
        if not isinstance(config, Mapping):
            raise ValueError(f"{path} must be a mapping")
        raw_nested = config.get("backoff")
        if raw_nested is not None:
            if not isinstance(raw_nested, Mapping):
                raise ValueError(f"{path}.backoff must be a mapping")
            _validate_keys(raw_nested, _BACKOFF_KEYS, f"{path}.backoff")
            nested = raw_nested
        flattened = {key: config[key] for key in _BACKOFF_KEYS if key in config}
    backoff: Mapping[str, Any] = {**flattened, **nested}
    initial_delay = (
        DEFAULT_INITIAL_DELAY_MS
        if backoff.get("initialDelayMs") is None
        else backoff["initialDelayMs"]
    )
    max_delay = (
        DEFAULT_MAX_DELAY_MS
        if backoff.get("maxDelayMs") is None
        else backoff["maxDelayMs"]
    )
    jitter_ratio = (
        DEFAULT_JITTER_RATIO
        if backoff.get("jitterRatio") is None
        else backoff["jitterRatio"]
    )

    if (
        not _is_finite_number(initial_delay)
        or initial_delay <= 0
        or initial_delay > MAX_TIMER_DELAY_MS
    ):
        raise ValueError(
            f"{path}.initialDelayMs must be a positive finite number no greater"
            f" than {MAX_TIMER_DELAY_MS}"
        )
    if (
        not _is_finite_number(max_delay)
        or max_delay <= 0
        or max_delay > MAX_TIMER_DELAY_MS
    ):
        raise ValueError(
            f"{path}.maxDelayMs must be a positive finite number no greater"
            f" than {MAX_TIMER_DELAY_MS}"
        )
    if initial_delay > max_delay:
        raise ValueError(
            f"{path}.initialDelayMs must be less than or equal to maxDelayMs"
        )
    if not _is_finite_number(jitter_ratio) or jitter_ratio < 0 or jitter_ratio > 1:
        raise ValueError(f"{path}.jitterRatio must be between 0 and 1")

    return (initial_delay, max_delay, jitter_ratio)


def resolve_retry_policy(
    config: RetryPolicyConfig | RetryPolicy | None = None,
    path: str = "retryPolicy",
) -> RetryPolicy:
    """Validate, default, and freeze a provider-owned retry policy."""
    if isinstance(config, RetryPolicy):
        return config
    if config is None:
        initial_delay, max_delay, jitter_ratio = _resolve_backoff(
            None, f"{path}.backoff"
        )
        return RetryPolicy(
            mode="normal",
            max_retries=DEFAULT_MAX_RETRIES,
            retryable_codes=DEFAULT_RETRYABLE_CODES,
            initial_delay_ms=initial_delay,
            max_delay_ms=max_delay,
            jitter_ratio=jitter_ratio,
        )
    if not isinstance(config, Mapping):
        raise TypeError(f"{path} must be a mapping")

    mode = config.get("mode")
    if mode == "normal":
        _validate_keys(config, _NORMAL_POLICY_KEYS, path)
        raw_max_retries = config.get("maxRetries")
        max_retries = (
            DEFAULT_MAX_RETRIES if raw_max_retries is None else raw_max_retries
        )
        raw_codes = config.get("retryableCodes")
        if raw_codes is None:
            retryable_codes = list(DEFAULT_RETRYABLE_CODES)
        elif isinstance(raw_codes, Sequence) and not isinstance(
            raw_codes, (str, bytes)
        ):
            retryable_codes = list(raw_codes)
        else:
            raise TypeError(f"{path}.retryableCodes must be a sequence of strings")
        if not is_safe_integer(max_retries) or max_retries < 0:
            raise ValueError(f"{path}.maxRetries must be a non-negative safe integer")
        if len(retryable_codes) == 0:
            raise ValueError(f"{path}.retryableCodes must not be empty")
        if any(not isinstance(code, str) or not code for code in retryable_codes):
            raise ValueError(
                f"{path}.retryableCodes must contain only non-empty strings"
            )
        if len(set(retryable_codes)) != len(retryable_codes):
            raise ValueError(f"{path}.retryableCodes must not contain duplicates")
        initial_delay, max_delay, jitter_ratio = _resolve_backoff(
            config, f"{path}.backoff"
        )
        return RetryPolicy(
            mode="normal",
            max_retries=max_retries,
            retryable_codes=tuple(retryable_codes),
            initial_delay_ms=initial_delay,
            max_delay_ms=max_delay,
            jitter_ratio=jitter_ratio,
        )

    if mode == "always":
        _validate_keys(config, _ALWAYS_POLICY_KEYS, path)
        initial_delay, max_delay, jitter_ratio = _resolve_backoff(
            config, f"{path}.backoff"
        )
        return RetryPolicy(
            mode="always",
            max_retries=None,
            retryable_codes=None,
            initial_delay_ms=initial_delay,
            max_delay_ms=max_delay,
            jitter_ratio=jitter_ratio,
        )

    raise ValueError(f'{path}.mode must be "normal" or "always"')
