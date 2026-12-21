"""Scoped offline fixtures for the production preflight."""
from datetime import datetime, timedelta, timezone

import pytest


@pytest.fixture
def offline_project(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the registry gates independently of a developer's project and probe expiry."""
    from vidgen import model_registry as registry
    from vidgen.config import settings

    monkeypatch.setattr(settings, "GOOGLE_CLOUD_PROJECT", "test-project")
    monkeypatch.setattr(settings, "GOOGLE_CLOUD_LOCATION", "test-region")
    monkeypatch.setattr(settings, "GCS_BUCKET", "fixture")
    for name in (settings.PROMO_GEMINI_MODEL, settings.CINEMATIC_IMAGE_MODEL or settings.PROMO_IMAGE_MODEL,
                 settings.PROMO_VEO_MODEL):
        region = (settings.GOOGLE_CLOUD_LOCATION if name == settings.PROMO_VEO_MODEL
                  else settings.PROMO_GEMINI_LOCATION)
        monkeypatch.setitem(registry.MODELS[name], "probe", {
            "project": settings.GOOGLE_CLOUD_PROJECT, "region": region, "successful": True,
            "expires": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        })
