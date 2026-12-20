"""Budget management for cinematic pipeline."""
from decimal import Decimal
from pathlib import Path

from vidgen.config import settings
from vidgen.utils.retry import AttemptBlocked


class BudgetExhausted(AttemptBlocked):
    pass


class Budget:
    """Production budget tracker."""
    
    def __init__(self, enabled: bool, *, budget_usd: float | str | None = None, 
                 veo_guard: int | None = None, image_limit: int | None = None,
                 gemini_limit: int | None = None, inclusive_cap: bool = False, **kwargs):
        self.enabled = enabled
        self.inclusive_cap = bool(inclusive_cap)
        self.limit = Decimal(str(settings.CINEMATIC_JOB_BUDGET_USD if budget_usd is None else budget_usd))
        
        # Set limits
        guard_max = int(settings.CINEMATIC_MAX_VEO_CLIPS if veo_guard is None else veo_guard)
        self.image_limit = int(settings.CINEMATIC_MAX_IMAGE_CALLS if image_limit is None else image_limit)
        self.gemini_limit = int(settings.CINEMATIC_MAX_GEMINI_CALLS if gemini_limit is None else gemini_limit)
        
        self.limits = {
            "gemini": self.gemini_limit,
            "imagen": self.image_limit,
            "gemini_image": self.image_limit,
            "veo": guard_max,
            "tts": settings.MAX_TTS_CALLS,
        }
        
        self.rates = {
            "gemini": Decimal(settings.PROMO_GEMINI_MAX_USD),
            "imagen": Decimal(settings.PROMO_IMAGE_USD),
            "gemini_image": Decimal(settings.PROMO_IMAGE_USD),
            "veo": Decimal(settings.PROMO_VEO_USD_PER_SECOND),
            "tts": Decimal(settings.PROMO_TTS_USD_PER_CHAR),
        }
        
        self.counters = {k: 0 for k in self.limits}
        self.spent = Decimal("0")
        self.reserved = Decimal("0")
        self.journal = kwargs.get("journal")
        self.storage = None
        self.remote = None
        self.run = None
    
    def reserve(self, provider: str, operation: str, **kwargs):
        """Reserve budget for an operation."""
        if not self.enabled:
            return
        
        if provider not in self.limits:
            raise ValueError(f"Unknown provider: {provider}")
        
        if self.counters[provider] >= self.limits[provider]:
            raise BudgetExhausted(f"{provider} budget exhausted ({self.limits[provider]} calls)")
        
        # Estimate cost
        if provider == "veo":
            duration = kwargs.get("duration", 8)
            cost = self.rates[provider] * Decimal(duration)
        elif provider == "tts":
            chars = kwargs.get("chars", 500)
            cost = self.rates[provider] * Decimal(chars)
        else:
            cost = self.rates[provider]
        
        total = self.spent + self.reserved + cost
        if self.inclusive_cap:
            exceeds = total > self.limit
        else:
            exceeds = total >= self.limit
        
        if exceeds:
            raise BudgetExhausted(f"Budget exhausted: ${total} > ${self.limit}")
        
        self.reserved += cost
        self.counters[provider] += 1
    
    def commit(self, actual_cost: float = 0.0):
        """Commit actual spend."""
        cost = Decimal(str(actual_cost))
        self.spent += cost
        self.reserved = max(Decimal("0"), self.reserved - cost)
    
    def operation(self, name: str):
        """Get operation record (stub for compatibility)."""
        return None
    
    def checkpoint(self, name: str, **kwargs):
        """Checkpoint budget state (stub for compatibility)."""
        pass
