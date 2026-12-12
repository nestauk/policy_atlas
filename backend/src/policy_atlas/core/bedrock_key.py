"""Where the Amazon Bedrock key for model calls comes from: stored, or made from the role.

In plain terms: the OpenAI-format address on Bedrock wants a "Bedrock API key" in
each request's ``Authorization`` header. There are two ways to have one, chosen by
``POLICY_ATLAS_BEDROCK_KEY_SOURCE``:

- ``stored`` (the default): a long-term key a person created, read from
  ``AWS_BEARER_TOKEN_BEDROCK``. It is a stored secret; one made with an end date
  must be remade by hand before that date.
- ``role``: the app makes a short-term key itself from the AWS credentials its
  container already has (the ECS task role; ECS is AWS's container service).
  Nothing is stored and no person renews anything.

A short-term key is the role's credentials signing one fixed request (AWS
Signature Version 4, "SigV4"), written as text: the same steps as AWS's
``aws-bedrock-token-generator`` package, done with ``botocore`` (already installed).
It lasts at most 12 hours and never past the role credentials' own end. The
:class:`RoleKeyProvider` keeps one key, makes a new one a few minutes before the
current one ends, and lets only one thread make it at a time.

The key is a password: it is never logged, put in an error message or traced.
"""

from __future__ import annotations

import base64
import os
import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

log = structlog.get_logger()

#: The variable that chooses where the key comes from.
KEY_SOURCE_ENV = "POLICY_ATLAS_BEDROCK_KEY_SOURCE"
#: Its values; the first is the default.
KEY_SOURCES = ("stored", "role")

#: The longest a short-term key may last (AWS's limit: 12 hours).
KEY_LIFETIME = timedelta(hours=12)
#: A new key is made when the current one has less than this left. botocore
#: renews role credentials when they have 10 to 15 minutes left, so a new key
#: normally has more than this margin to run.
RENEW_MARGIN = timedelta(minutes=5)

# The request a short-term key signs, as AWS's token generator writes it.
_HOST = "bedrock.amazonaws.com"
_SERVICE = "bedrock"
_PREFIX = "bedrock-api-key-"
_VERSION = "&Version=1"


class BedrockKeyError(RuntimeError):
    """No Bedrock key could be made from the role credentials, and none is still valid."""


def key_source() -> str:
    """The key source this process is set to (``stored`` or ``role``).

    Raises:
        RuntimeError: If ``POLICY_ATLAS_BEDROCK_KEY_SOURCE`` holds another value.
    """
    value = (os.environ.get(KEY_SOURCE_ENV) or KEY_SOURCES[0]).strip().lower()
    if value not in KEY_SOURCES:
        raise RuntimeError(f"{KEY_SOURCE_ENV} must be one of {KEY_SOURCES}, got {value!r}")
    return value


def make_key(credentials: Any, region: str, lifetime_s: int) -> str:
    """Make one short-term Bedrock key by signing AWS's fixed request.

    Args:
        credentials: Frozen AWS credentials (access key, secret key, session token).
        region: The AWS Region the key works in (it works only there).
        lifetime_s: Seconds the key is valid for, at most 12 hours.

    Returns:
        The key: ``bedrock-api-key-`` then the signed request address, base64-encoded.
    """
    from botocore.auth import SigV4QueryAuth
    from botocore.awsrequest import AWSRequest

    request = AWSRequest(
        method="POST",
        url=f"https://{_HOST}/",
        headers={"host": _HOST},
        params={"Action": "CallWithBearerToken"},
    )
    SigV4QueryAuth(credentials, _SERVICE, region, expires=lifetime_s).add_auth(request)
    signed = str(request.url).replace("https://", "") + _VERSION
    return _PREFIX + base64.b64encode(signed.encode("utf-8")).decode("utf-8")


def _role_credentials() -> Any:
    """The process's AWS credentials from botocore's usual chain (the task role on ECS)."""
    import botocore.session

    credentials = botocore.session.get_session().get_credentials()
    if credentials is None:
        raise BedrockKeyError("no AWS credentials found to make a Bedrock key from")
    return credentials


class RoleKeyProvider:
    """Makes, keeps and renews a short-term Bedrock key from the role's credentials.

    Call it (or :meth:`current`) for the key to send. It is safe to call from many
    threads: only one makes a new key at a time, and the rest use the current one.

    Args:
        region: The AWS Region the key is made for.
        credentials: botocore credentials, or a function that returns them;
            the process's credential chain by default. Read on first use, never
            at import.
        now: The clock (timezone-aware). Tests pass a fake one.
    """

    def __init__(
        self,
        region: str,
        *,
        credentials: Callable[[], Any] = _role_credentials,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._region = region
        self._load_credentials = credentials
        self._credentials: Any = None
        self._now = now
        self._lock = threading.Lock()
        self._key: tuple[str, datetime] | None = None

    def __call__(self) -> str:
        return self.current()

    def current(self) -> str:
        """The key to send now, making a new one first when the current one is near its end.

        Raises:
            BedrockKeyError: If a new key could not be made and the current one
                has ended (or there is none).
        """
        held = self._key
        if held is not None and self._now() < held[1] - RENEW_MARGIN:
            return held[0]
        with self._lock:
            held = self._key
            now = self._now()
            if held is not None and now < held[1] - RENEW_MARGIN:
                return held[0]  # another thread renewed it while this one waited
            try:
                self._key = held = self._renew(now)
            except Exception as exc:
                # The error's class only: never its text, nor the key.
                log.error("bedrock_key.renew_failed", error=type(exc).__name__)
                if held is not None and now < held[1]:
                    return held[0]
                raise BedrockKeyError(
                    f"could not make a Bedrock key from the role credentials ({type(exc).__name__})"
                ) from exc
            log.info("bedrock_key.renewed", expires_at=held[1].isoformat())
            return held[0]

    def _renew(self, now: datetime) -> tuple[str, datetime]:
        if self._credentials is None:
            self._credentials = self._load_credentials()
        frozen = self._credentials.get_frozen_credentials()  # botocore refreshes them if due
        ends = now + KEY_LIFETIME
        # botocore keeps the role credentials' end only in this attribute; static
        # credentials (a developer's own keys) have none and allow the full 12 hours.
        credentials_end = getattr(self._credentials, "_expiry_time", None)
        if credentials_end is not None:
            ends = min(ends, credentials_end)
        lifetime_s = int((ends - now).total_seconds())
        if lifetime_s <= 0:
            raise BedrockKeyError("the role credentials have already ended")
        return make_key(frozen, self._region, lifetime_s), now + timedelta(seconds=lifetime_s)


_provider: RoleKeyProvider | None = None
_provider_lock = threading.Lock()


def role_key_provider() -> RoleKeyProvider:
    """The process's one :class:`RoleKeyProvider`, made on first use.

    Its Region is ``AWS_REGION`` (set by ECS), London by default, as for the
    other Bedrock clients.
    """
    global _provider
    with _provider_lock:
        if _provider is None:
            _provider = RoleKeyProvider(os.environ.get("AWS_REGION") or "eu-west-2")
        return _provider
