"""账号与密码安全：PBKDF2-HMAC-SHA256 + 随机盐 + 连续失败防爆破冷却。"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from collections.abc import Callable

ITERATIONS = 200_000
_SALT_BYTES = 16
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 30


def hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """返回 (hash_hex, salt_hex)。salt 为空时随机生成。"""
    if salt is None:
        salt = secrets.token_hex(_SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), ITERATIONS
    )
    return digest.hex(), salt


def verify_password(password: str, expected_hash: str, salt: str) -> bool:
    actual, _ = hash_password(password, salt)
    return hmac.compare_digest(actual, expected_hash)


def validate_password(password: str) -> str | None:
    """返回错误信息；合法返回 None。"""
    if len(password) < 6:
        return "密码至少 6 位"
    if password.isdigit():
        return "密码不能为纯数字，请加入字母"
    return None


class LoginAttemptTracker:
    """按账号追踪连续登录失败次数，超限触发冷却锁定（支持注入时钟便于单测）。"""

    def __init__(
        self,
        max_attempts: int = MAX_LOGIN_ATTEMPTS,
        lockout_seconds: int = LOCKOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.max_attempts = max_attempts
        self.lockout_seconds = lockout_seconds
        self._clock = clock
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    def remaining_lockout(self, username: str) -> int:
        until = self._locked_until.get(username, 0.0)
        now = self._clock()
        if until <= now:
            if username in self._locked_until:
                del self._locked_until[username]
                self._failures.pop(username, None)
            return 0
        return max(1, int(round(until - now)))

    def record_failure(self, username: str) -> tuple[int, int]:
        """记录一次失败，返回 (当前连续失败次数, 剩余锁定秒数)。"""
        count = self._failures.get(username, 0) + 1
        self._failures[username] = count
        if count >= self.max_attempts:
            self._locked_until[username] = self._clock() + self.lockout_seconds
            return count, self.lockout_seconds
        return count, 0

    def record_success(self, username: str) -> None:
        self._failures.pop(username, None)
        self._locked_until.pop(username, None)
