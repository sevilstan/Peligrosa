"""Admin panel access: one password, a signed session cookie, login throttling.

No accounts or roles: the panel is for the operator alone.
"""

import hashlib
import hmac
import time
from collections import defaultdict, deque

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

MIN_PASSWORD_LENGTH = 12
COOKIE_NAME = "peligrosa_admin"


def check_password_strength(password: str) -> None:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise RuntimeError(f"ADMIN_PANEL_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters.")


def password_matches(given: str, expected: str) -> bool:
    """Constant-time comparison (hashed first so lengths do not leak)."""
    a = hashlib.sha256((given or "").encode()).digest()
    b = hashlib.sha256(expected.encode()).digest()
    return hmac.compare_digest(a, b)


class SessionSigner:
    """Signs the login cookie. The key derives from the password, so changing
    the password logs everyone out."""

    def __init__(self, password: str, max_age_seconds: int):
        key = hashlib.sha256(("peligrosa-admin-session:" + password).encode()).hexdigest()
        self._serializer = URLSafeTimedSerializer(key, salt="admin-session")
        self.max_age = max_age_seconds
        self._csrf_key = ("csrf:" + key).encode()

    def issue(self) -> str:
        return self._serializer.dumps({"admin": True})

    def csrf_token(self, session_cookie: str) -> str:
        """Proof that a form came from a page this session was shown."""
        return hmac.new(self._csrf_key, session_cookie.encode(), hashlib.sha256).hexdigest()

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        try:
            data = self._serializer.loads(token, max_age=self.max_age)
        except (BadSignature, SignatureExpired):
            return False
        return data == {"admin": True}


class LoginLimiter:
    """Stops password guessing: a few failures per address, and a lower
    overall ceiling so rotating addresses does not help either."""

    def __init__(
        self,
        per_address: int = 5,
        overall: int = 30,
        window_seconds: int = 15 * 60,
        clock=time.monotonic,
    ):
        self.per_address = per_address
        self.overall = overall
        self.window = window_seconds
        self.clock = clock
        self._by_address: dict[str, deque] = defaultdict(deque)
        self._all: deque = deque()

    def _trim(self, queue: deque) -> None:
        cutoff = self.clock() - self.window
        while queue and queue[0] <= cutoff:
            queue.popleft()

    def blocked(self, address: str) -> bool:
        self._trim(self._all)
        mine = self._by_address[address]
        self._trim(mine)
        return len(mine) >= self.per_address or len(self._all) >= self.overall

    def failed(self, address: str) -> None:
        now = self.clock()
        self._by_address[address].append(now)
        self._all.append(now)

    def succeeded(self, address: str) -> None:
        self._by_address.pop(address, None)
