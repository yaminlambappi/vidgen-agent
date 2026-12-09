"""Per-job reservations. Every attempted provider submission counts."""
from decimal import Decimal

from vidgen.config import settings
from vidgen.utils.retry import AttemptBlocked


class BudgetExhausted(AttemptBlocked):
    pass


class Budget:
    def __init__(self, enabled: bool, *, max_veo_clips: int | None = None,
                 budget_usd: float | str | None = None, veo_guard: int | None = None,
                 gemini_limit: int | None = None, image_limit: int | None = None,
                 inclusive_cap: bool = False, extra_providers: dict[str, tuple[int, str]] | None = None):
        """budget_usd overrides JOB_BUDGET_USD for one job; veo_guard overrides the MAX_VEO_CLIPS guard.

        Both overrides are used by the ads pipeline, which sizes them from an explicit cost estimate.
        Cinematic mode passes a higher veo_guard, image_limit, and gemini_limit, and sets
        inclusive_cap so a reservation that lands exactly on the dollar cap is allowed.
        extra_providers maps a provider name to (call ceiling, usd per unit).
        """
        self.enabled = enabled
        self.inclusive_cap = bool(inclusive_cap)
        self.limit = Decimal(str(settings.JOB_BUDGET_USD if budget_usd is None else budget_usd))
        guard_max = int(settings.MAX_VEO_CLIPS if veo_guard is None else veo_guard)
        veo_limit = guard_max if max_veo_clips is None else int(max_veo_clips)
        if veo_limit < 0:
            raise ValueError("max_veo_clips must be nonnegative")
        if veo_limit > guard_max:
            raise ValueError(f"max_veo_clips ({veo_limit}) exceeds MAX_VEO_CLIPS budget guard ({guard_max})")
        self.image_limit = int(settings.MAX_IMAGE_CALLS if image_limit is None else image_limit)
        self.gemini_limit = int(settings.MAX_GEMINI_CALLS if gemini_limit is None else gemini_limit)
        if self.image_limit < 0 or self.gemini_limit < 0:
            raise ValueError("call ceilings must be nonnegative")
        self.limits = dict(gemini=self.gemini_limit, imagen=self.image_limit,
                           gemini_image=self.image_limit,
                           veo=veo_limit, tts=settings.MAX_TTS_CALLS, alignment=settings.MAX_TTS_CALLS)
        self.extra_rates: dict[str, Decimal] = {}
        for name, (ceiling, rate) in (extra_providers or {}).items():
            if name in self.limits:
                raise ValueError(f"extra provider {name} collides with a built-in provider")
            self.limits[name] = int(ceiling)
            self.extra_rates[name] = Decimal(str(rate))
        self.calls = dict.fromkeys(self.limits, 0)
        self.costs = dict.fromkeys(self.limits, Decimal(0))
        self.events: list[dict] = []
        self.denials: list[str] = []
        if not self.limit.is_finite() or self.limit < 0:
            raise ValueError("JOB_BUDGET_USD must be a finite nonnegative dollar amount")

    @property
    def total(self):
        return sum(self.costs.values(), Decimal(0))

    def reserve(self, provider: str, operation: str, units: int = 1) -> None:
        rates = dict(gemini=settings.PROMO_GEMINI_MAX_USD, imagen=settings.PROMO_IMAGE_USD,
                     gemini_image=settings.PROMO_IMAGE_USD,
                     veo=settings.PROMO_VEO_USD_PER_SECOND, tts=settings.PROMO_TTS_USD_PER_CHAR,
                     alignment="0.0005")
        rates.update(self.extra_rates)
        if provider not in rates:
            raise ValueError(f"unknown provider {provider}")
        unit_rate = Decimal(str(rates[provider]))
        amount = unit_rate * units
        if not amount.is_finite() or amount <= 0:
            raise ValueError(f"{provider} reservation must be a finite positive amount")
        reason = ""
        if not self.enabled:
            reason = "paid providers disabled"
        elif provider in ("imagen", "gemini_image") and self.calls["imagen"] + self.calls["gemini_image"] >= self.image_limit:
            reason = "image call ceiling reached"
        elif self.calls[provider] >= self.limits[provider]:
            reason = f"{provider} call ceiling reached"
        elif (self.total + amount > self.limit) if self.inclusive_cap else (self.total + amount >= self.limit):
            reason = "job dollar ceiling reached"
        if reason:
            self.denials.append(f"{operation}: {reason}")
            raise BudgetExhausted(reason)
        self.calls[provider] += 1
        self.costs[provider] += amount
        self.events.append(dict(
            provider=provider, operation=operation, units=units,
            rate_usd_per_unit=float(unit_rate), reserved_usd=float(amount),
        ))

    def restore(self, events: list[dict]) -> None:
        """Reapply reservations already made in an earlier phase of the same job."""
        for event in events:
            provider = event["provider"]
            amount = Decimal(str(event["reserved_usd"]))
            self.calls[provider] = self.calls.get(provider, 0) + 1
            self.costs[provider] = self.costs.get(provider, Decimal(0)) + amount
            self.events.append(dict(event))

    def report(self) -> dict:
        veo_rate = float(Decimal(str(settings.PROMO_VEO_USD_PER_SECOND)))
        veo_seconds = sum(e["units"] for e in self.events if e["provider"] == "veo")
        return dict(
            budget_usd=float(self.limit),
            max_veo_clips=self.limits["veo"],
            estimated_cost_usd=float(self.total),
            veo_model=settings.PROMO_VEO_MODEL,
            veo_generate_audio=False,
            veo_rate_usd_per_second=veo_rate,
            veo_seconds_billed=veo_seconds,
            billing_note=(
                f"Veo cost estimates use PROMO_VEO_USD_PER_SECOND=${veo_rate:.2f}/sec "
                f"({settings.PROMO_VEO_MODEL}, 1080p, generate_audio=False). "
                "Compare against your Vertex AI Cloud Billing invoice for actual billed rate."
            ),
            providers={name: dict(calls=count, estimated_cost_usd=float(self.costs[name]))
                       for name, count in self.calls.items()},
            attempts=self.events, skipped=self.denials,
        )
