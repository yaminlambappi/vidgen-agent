"""Per-job reservations. Every attempted provider submission counts."""
import fcntl
import time
import uuid
import hashlib
import json
import os
from pathlib import Path
from decimal import Decimal
from typing import Any, Callable, Protocol

Event = dict[str, Any]

from vidgen.config import settings
from vidgen.utils.retry import AttemptBlocked


class AllowanceStore(Protocol):
    def read_state(self, remote_path: str) -> tuple[bytes, int] | None: ...
    def write_state(self, remote_path: str, value: bytes, generation: int = 0) -> bool: ...


class BudgetExhausted(AttemptBlocked):
    pass


class Budget:
    def __init__(self, enabled: bool, *, journal: Path | None = None, max_veo_clips: int | None = None,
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
        self.check_active: Callable[[],None] = lambda: None
        self.journal = journal
        self.storage: AllowanceStore | None = None
        self.remote = ""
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
        self.events: list[Event] = []
        self.denials: list[str] = []
        if not self.limit.is_finite() or self.limit < 0:
            raise ValueError("JOB_BUDGET_USD must be a finite nonnegative dollar amount")

        if journal and journal.is_file():
            self.restore(json.loads(journal.read_text()))

    def bind_owner(self, storage: AllowanceStore) -> None:
        """One GCS generation-checked ledger per owner grant, including across retries/jobs."""
        if not settings.OWNER_RUN_ID or not settings.OWNER_BUDGET_USD or not storage:
            raise BudgetExhausted("live work requires an owner run ID, explicit owner budget and shared ledger")
        grant = Decimal(settings.OWNER_BUDGET_USD)
        if not grant.is_finite() or grant <= 0:
            raise BudgetExhausted("invalid owner budget")
        self.limit = min(self.limit, grant)
        self.storage = storage
        key = hashlib.sha256(settings.OWNER_RUN_ID.encode()).hexdigest()
        self.remote = f"promo/allowances/{key}.json"
        self._reload(self._read()[0])

    def _read(self) -> tuple[list[Event],int]:
        if self.storage:
            value = self.storage.read_state(self.remote)
            return (json.loads(value[0]), value[1]) if value else ([], 0)
        if self.journal:
            return (json.loads(self.journal.read_text()) if self.journal.exists() else []), 0
        return self.events, 0

    def _reload(self, rows:list[Event]) -> None:
        self.events = []
        self.calls = dict.fromkeys(self.limits, 0)
        self.costs = dict.fromkeys(self.limits, Decimal(0))
        self.restore(rows)

    def _change(self, apply: Callable[[],None]) -> None:
        if self.storage:
            for _ in range(10):
                rows, generation = self._read()
                self._reload(rows)
                apply()
                if self.storage.write_state(self.remote, json.dumps(self.events).encode(), generation):
                    return
            raise BudgetExhausted("concurrent ledger update failed")
        elif self.journal:
            self.journal.parent.mkdir(parents=True, exist_ok=True)
            with self.journal.with_suffix(".lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self._reload(self._read()[0])
                apply()
                temp = self.journal.with_suffix(".tmp")
                with temp.open("w") as f:
                    json.dump(self.events, f)
                    f.flush()
                    os.fsync(f.fileno())
                temp.replace(self.journal)
        else:
            apply()

    def operation(self, name: str) -> Event | None:
        rows, _ = self._read()
        return next((e for e in reversed(rows) if e["operation"] == name), None)

    def checkpoint(self, name:str, **fields:Any) -> None:
        def update() -> None:
            event = next(e for e in reversed(self.events) if e["operation"] == name)
            allowed = {"reserved": {"retryable", "polling", "received", "completed", "unknown"},
                       "received": {"completed", "failed"},
                       "polling": {"completed", "failed", "polling"}, "completed": {"completed"}}
            if fields.get("status", event["status"]) not in allowed.get(event["status"], set()):
                raise BudgetExhausted("invalid operation transition")
            if {"provider","units","attempt_id","exposure","reserved_usd","operation","fingerprint"} & fields.keys():
                raise BudgetExhausted("immutable reservation fields")
            for field in ("model", "prompt_version", "sha256", "operation_id"):
                if field in fields and field in event and fields[field] != event[field]:
                    raise BudgetExhausted("immutable operation evidence")
            event.update(fields, updated=time.time())
        self._change(update)

    @property
    def total(self) -> Decimal:
        return sum(self.costs.values(), Decimal(0))

    def reserve(self, provider: str, operation: str, units: int = 1, *,
                model: str | None = None, prompt_version: str | None = None) -> None:
        self.check_active()
        if not operation or type(units) is not int or units <= 0:
            raise ValueError("positive units and a named operation are required")
        self._change(lambda: self._reserve(provider, operation, units, model, prompt_version))

    def _reserve(self, provider: str, operation: str, units: int,
                 model: str | None, prompt_version: str | None) -> None:
        if self.storage or self.journal:
            prior = next((e for e in reversed(self.events) if e["operation"] == operation), None)
            if prior and prior.get("status") != "retryable":
                raise BudgetExhausted("pending or completed operation must be reconciled before submission")
        unit_rate = self.estimate_cost(provider)
        amount = unit_rate * units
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
            provider=provider, operation=operation, units=units, status="reserved", attempt_id=uuid.uuid4().hex, created=time.time(),
            exposure=str(amount), fingerprint=hashlib.sha256(operation.encode()).hexdigest(),
            rate_usd_per_unit=float(unit_rate), reserved_usd=float(amount),
        ))
        if model is not None:
            self.events[-1]["model"] = model
        if prompt_version is not None:
            self.events[-1]["prompt_version"] = prompt_version

    def estimate_cost(self, provider: str, units: int = 1) -> Decimal:
        rates: dict[str, str | Decimal] = dict(gemini=settings.PROMO_GEMINI_MAX_USD, imagen=settings.PROMO_IMAGE_USD,
                     gemini_image=settings.PROMO_IMAGE_USD,
                     veo=settings.PROMO_VEO_USD_PER_SECOND, tts=settings.PROMO_TTS_USD_PER_CHAR,
                     )
        rates.update(self.extra_rates)
        if provider not in rates:
            raise ValueError(f"unknown provider {provider}")
        unit_rate = Decimal(str(rates[provider]))
        amount = unit_rate * units
        if not amount.is_finite() or amount <= 0:
            raise ValueError(f"{provider} reservation must be a finite positive amount")
        return amount

    def restore(self, events: list[Event]) -> None:
        """Reapply reservations already made in an earlier phase of the same job."""
        for event in events:
            provider = event["provider"]
            amount = Decimal(str(event.get("exposure", event["reserved_usd"])))
            if not amount.is_finite() or amount <= 0:
                raise ValueError("invalid persisted exposure")
            self.calls[provider] = self.calls.get(provider, 0) + 1
            self.costs[provider] = self.costs.get(provider, Decimal(0)) + amount
            self.events.append(dict(event))

    def report(self) -> Event:
        veo_rate = float(Decimal(str(settings.PROMO_VEO_USD_PER_SECOND)))
        veo_seconds = sum(e["units"] for e in self.events if e["provider"] == "veo")
        return dict(
            budget_usd=float(self.limit),
            max_veo_clips=self.limits["veo"],
            estimated_cost_usd=float(self.total),
            veo_model=settings.PROMO_VEO_MODEL,
            veo_generate_audio=False,
            veo_rate_usd_per_second=veo_rate,
            veo_seconds_billed=0 if not veo_seconds else None,
            veo_seconds_reserved=veo_seconds,
            confirmed_billing_usd=None if self.events else 0,
            infrastructure_usd=None,
            billing_note=(
                f"Veo cost estimates use PROMO_VEO_USD_PER_SECOND=${veo_rate:.2f}/sec "
                f"({settings.PROMO_VEO_MODEL}, 1080p, generate_audio=False). "
                "Compare against your Vertex AI Cloud Billing invoice for actual billed rate."
            ),
            providers={name: dict(calls=count, estimated_cost_usd=float(self.costs[name]))
                       for name, count in self.calls.items()},
            exposure_usd={key: float(sum(Decimal(str(e.get("exposure", e["reserved_usd"]))) for e in self.events
                                          if e["status"] in states))
                          for key, states in {"uncertain": {"reserved", "unknown"}, "committed": {"polling", "received", "completed", "failed"},
                                              "retryable": {"retryable"}}.items()},
            attempts=self.events, skipped=self.denials,
        )
