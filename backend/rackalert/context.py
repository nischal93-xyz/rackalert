"""Process-wide service container stored on ``app.state.ctx``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import Settings
from .db import Database
from .domain import Priority, StepUpPolicy
from .security.crypto import SecretBox
from .security.passwords import PasswordService
from .security.ratelimit import SlidingWindowLimiter


@dataclass
class AppContext:
    settings: Settings
    db: Database
    passwords: PasswordService
    box: SecretBox
    login_limiter: SlidingWindowLimiter
    ip_limiter: SlidingWindowLimiter
    step_up_policy: StepUpPolicy
    extras: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def build(cls, settings: Settings) -> AppContext:
        return cls(
            settings=settings,
            db=Database(settings.database_url),
            passwords=PasswordService(
                settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism
            ),
            box=SecretBox(settings.data_key.get_secret_value()),
            login_limiter=SlidingWindowLimiter(settings.login_max_per_minute, 60),
            ip_limiter=SlidingWindowLimiter(settings.login_max_per_minute * 6, 60),
            step_up_policy=StepUpPolicy(Priority(p) for p in settings.step_up_priorities),
        )
