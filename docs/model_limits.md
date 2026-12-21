# Provider limitations observed offline

## Synchronous score submissions

On 2026-12-21 a mocked HTTP 503 from the installed `google-genai==2.20.0` interactions transport triggered two POST attempts with `HttpRetryOptions(attempts=1)`. The same experiment with zero also produced two attempts. The score adapter now uses a dedicated client with `interactions.sdk_configuration.retry_config = None`. This configuration is specific to the installed SDK. Re-run the transport test after upgrades. A missing or incompatible control must stop the request.

The offline test intercepts HTTP calls and denies socket connections. It covers completed audio, a still-processing response and a 503 error. Only a confirmed, validated PCM WAV is eligible for mixing. The SDK accepts an inline WAV response format in the request serializer. Support for that request on a particular deployed model, its returned format, generation quality, billable units and pricing remain unverified. A model list cannot establish those facts.

```bash
FILM_MODE=simulation ALLOW_REAL_GENERATION=false python -m pytest -q tests/test_audio_sources.py -k score_sdk
```

## Speech

The default voice in `vidgen/config.py` belongs to a different family from the speech entry in `config/models.yaml`. The checked-in SDK evidence also lacks an exact voice list. Live speech preflight blocks until the selected voice has matching licensed registry metadata, current project and voice evidence, and a sufficient reservation rate. The adapter requests LINEAR16 at 48 kHz and disables automatic speech retries. Only mocked speech calls and local eSpeak simulation were exercised.

See [ADR 003](decisions/003-audio-sources.md) for recovery states and remaining manual reconciliation cases.
