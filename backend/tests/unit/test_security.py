from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.ids import uuid7
from app.core.security import (
    InvalidTokenError,
    create_access_token,
    decode_access_token,
    hash_password,
    hash_refresh_token,
    new_refresh_token,
    verify_password,
)
from app.security.rate_limit import RateLimiter


@pytest.fixture
def cfg() -> Settings:
    return Settings(jwt_secret=SecretStr("s" * 40), _env_file=None)  # type: ignore[call-arg]


def test_password_hash_is_argon2id_and_verifies() -> None:
    hashed = hash_password("a long passphrase")
    assert hashed.startswith("$argon2id$")
    assert verify_password(hashed, "a long passphrase")
    assert not verify_password(hashed, "a long passphrasE")
    assert not verify_password("not-a-hash", "anything")


def test_access_token_round_trip(cfg: Settings) -> None:
    user_id, sid = uuid.uuid4(), uuid.uuid4()
    claims = decode_access_token(cfg, create_access_token(cfg, user_id, sid))
    assert (claims.user_id, claims.session_id) == (user_id, sid)
    assert claims.expires_at - claims.issued_at == timedelta(seconds=cfg.access_token_ttl_seconds)


def _forge(cfg: Settings, secret: str | None = None, **overrides: object) -> str:
    now = int(time.time())
    payload: dict[str, object] = {
        "sub": str(uuid.uuid4()),
        "sid": str(uuid.uuid4()),
        "iss": cfg.jwt_issuer,
        "aud": cfg.jwt_audience,
        "iat": now,
        "exp": now + 60,
        "typ": "access",
    }
    payload.update(overrides)
    return jwt.encode(payload, secret or cfg.jwt_secret.get_secret_value(), algorithm="HS256")


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "someone-else"},
        {"iss": "evil"},
        {"exp": int(time.time()) - 10},
        {"typ": "refresh"},
        {"sub": "not-a-uuid"},
    ],
)
def test_invalid_access_tokens_are_rejected(cfg: Settings, overrides: dict[str, object]) -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token(cfg, _forge(cfg, **overrides))


def test_token_signed_with_other_secret_is_rejected(cfg: Settings) -> None:
    with pytest.raises(InvalidTokenError):
        decode_access_token(cfg, _forge(cfg, secret="x" * 40))


def test_alg_none_is_rejected(cfg: Settings) -> None:
    token = jwt.encode({"sub": str(uuid.uuid4())}, key=None, algorithm="none")  # type: ignore[arg-type]
    with pytest.raises(InvalidTokenError):
        decode_access_token(cfg, token)


def test_refresh_tokens_are_random_and_stored_hashed() -> None:
    token, digest = new_refresh_token()
    other, _ = new_refresh_token()
    assert token != other and len(token) >= 60
    assert digest == hash_refresh_token(token) and token not in digest


def test_uuid7_is_version_7_and_time_ordered() -> None:
    first, second = uuid7(), uuid7()
    assert first.version == 7 and first.variant == uuid.RFC_4122
    assert first.int >> 80 <= second.int >> 80
    ms = first.int >> 80
    assert abs(datetime.fromtimestamp(ms / 1000, UTC) - datetime.now(UTC)) < timedelta(seconds=5)


def test_rate_limiter_blocks_after_limit_and_resets() -> None:
    limiter = RateLimiter()
    for _ in range(3):
        assert limiter.retry_after("k", 3, 60) is None
        limiter.hit("k", 60)
    wait = limiter.retry_after("k", 3, 60)
    assert wait is not None and 1 <= wait <= 60
    limiter.reset("k")
    assert limiter.retry_after("k", 3, 60) is None
