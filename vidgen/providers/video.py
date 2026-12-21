"""Veo video generation — confirmed working: veo-3.1-generate-001 on vidgen-504817."""
import hashlib
import random
import tempfile
import time
import uuid
from pathlib import Path
from typing import Iterable, Optional
from google import genai
from google.genai import types
from vidgen.providers.base import VideoGenerator, GenerationJob
from vidgen.config import settings, MODELS
from vidgen.utils.retry import AttemptBlocked, RateLimitExhausted, call_with_retry


class MockVideoGenerator(VideoGenerator):
    def generate_shot(self, prompt, output_uri, duration=8, project_id="", shot_id="",
                      reference_assets=None, aspect_ratio="16:9", generate_audio=False, **_):
        import time as t; t.sleep(0.1)
        return GenerationJob(job_id=uuid.uuid4().hex, prompt=prompt, duration=duration, project_id=project_id, shot_id=shot_id, status="completed",
                             artifact_uri=f"{output_uri.rstrip('/')}/mock_{uuid.uuid4().hex[:8]}.mp4")


class VeoVideoGenerator(VideoGenerator):
    def __init__(self) -> None:
        self.client = genai.Client(
            vertexai=True,
            project=settings.GOOGLE_CLOUD_PROJECT,
            location=settings.GOOGLE_CLOUD_LOCATION,
            http_options=types.HttpOptions(timeout=120_000, retry_options=types.HttpRetryOptions(attempts=1)),
        )
        self.model = settings.VEO_MODEL  # veo-3.1-generate-001

    def _build_config(self, duration_seconds: int, output_uri: str, reference_assets: Iterable[dict] = (),
                      aspect_ratio: str = "16:9", generate_audio: bool = False,
                      negative_prompt: str = "", seed: Optional[int] = None, resolution: str = "",
                      last_frame: str | None = None, compression_quality: str = "",
                      fps: int | None = None):
        args = dict(
            aspect_ratio=aspect_ratio or "16:9",
            duration_seconds=duration_seconds,
            number_of_videos=1,
            output_gcs_uri=output_uri,
            # Veo audio stays off; voice, score, and SFX are mixed in FFmpeg.
            generate_audio=bool(generate_audio),
        )
        if negative_prompt:
            args["negative_prompt"] = negative_prompt
        if seed is not None:
            args["seed"] = int(seed)
        if resolution:
            args["resolution"] = resolution
        if last_frame:
            args["last_frame"] = types.Image.from_file(location=last_frame)
        if compression_quality:
            quality = getattr(types.VideoCompressionQuality, compression_quality, compression_quality)
            args["compression_quality"] = quality
        if fps:
            args["fps"] = int(fps)
        references = []
        for asset in reference_assets:
            uri = asset.get("uri", "")
            if not uri.startswith("gs://"):
                raise ValueError(f"Veo reference must be a GCS URI, got {uri!r}")
            role = asset.get("metadata", {}).get("role", "")
            # VideoGenerationReferenceType has exactly two valid values in the SDK:
            #   ASSET  — character/product/vehicle/object/environment identity references
            #   STYLE  — cinematic style references
            # "SUBJECT" is NOT a valid value and will cause a 400 INVALID_ARGUMENT.
            ref_type = "STYLE" if role == "cinematic_style" else "ASSET"
            references.append(types.VideoGenerationReferenceImage(
                image=types.Image(gcs_uri=uri, mime_type=asset.get("metadata", {}).get("mime_type", "image/png")),
                reference_type=ref_type))
        if references:
            args["reference_images"] = references
        supported = set(types.GenerateVideosConfig.model_fields)
        return types.GenerateVideosConfig(**{k: v for k, v in args.items() if k in supported})

    def _poll(self, operation, timeout_seconds: int | None = None):
        deadline = time.monotonic() + (timeout_seconds or settings.VEO_TIMEOUT_SECONDS)
        delay = 5.0
        while time.monotonic() < deadline:
            try:
                operation = self.client.operations.get(operation=operation)
            except Exception:
                pass
            if operation.done:
                return operation
            time.sleep(min(delay, 30) + random.uniform(0, 2))
            delay = min(delay * 1.5, 30)
        return operation

    def _extract_uri(self, operation, output_uri: str, shot_id: str) -> Optional[str]:
        from vidgen.providers.storage import CloudStorageProvider
        resp = getattr(operation, "response", None) or getattr(operation, "result", None)
        if not resp:
            return None
        videos = getattr(resp, "generated_videos", None) or getattr(resp, "videos", None)
        if not videos:
            return None
        video = getattr(videos[0], "video", videos[0])
        uri = getattr(video, "uri", None) or getattr(video, "gcs_uri", None)
        if uri:
            return uri
        vbytes = getattr(video, "video_bytes", None)
        if vbytes:
            with tempfile.TemporaryDirectory(prefix="veo-", dir=settings.VIDGEN_WORK_ROOT) as work:
                local = Path(work) / "take.mp4"
                local.write_bytes(vbytes)
                return CloudStorageProvider().upload(str(local), f"{output_uri}{uuid.uuid4().hex}.mp4")
        return None

    def generate_shot(self, prompt: str, output_uri: str, duration: int = 8,
                      project_id: str = "", shot_id: str = "", reference_assets: Iterable[dict] = (),
                      aspect_ratio: str = "16:9", generate_audio: bool = False,
                      negative_prompt: str = "", seed: Optional[int] = None, resolution: str = "",
                      first_frame: str | None = None, before_submit=None, ledger=None,
                      timeout_seconds: int | None = None,
                      last_frame: str | None = None, extend_video: str | None = None,
                      compression_quality: str = "", fps: int | None = None, **_) -> GenerationJob:
        if not output_uri.endswith("/"):
            output_uri += "/"
        # When reference images are supplied (reference_to_video mode),
        # Veo only supports duration=8 seconds. Enforce unconditionally when refs present.
        # Without references, snap to nearest valid duration from settings.
        ref_list = list(reference_assets) if not isinstance(reference_assets, (list, tuple)) else list(reference_assets)
        if ref_list and (first_frame or last_frame or extend_video):
            raise ValueError("reference assets cannot be combined with frame inputs or extension")
        if (last_frame and not first_frame) or (extend_video and first_frame):
            raise ValueError("invalid frame and extension combination")
        constraints = MODELS.get(self.model, {}).get("constraints", {})
        valid = constraints.get("durations", [])
        if not valid or aspect_ratio not in constraints["aspect_ratios"] or (resolution and resolution not in constraints["resolutions"]):
            raise ValueError("video model constraints unknown or unsupported")
        if fps and fps != constraints["fps"]:
            raise ValueError("unsupported video frame rate")
        dur = constraints["reference_seconds"] if ref_list else min(valid, key=lambda d: abs(d - duration))
        extending = bool(extend_video)
        config = self._build_config(
            dur, output_uri, ref_list,
            aspect_ratio=aspect_ratio or "16:9",
            generate_audio=generate_audio,
            negative_prompt=negative_prompt,
            seed=seed,
            resolution=resolution,
            last_frame=None if extending else last_frame,
            compression_quality=compression_quality,
            fps=fps,
        )

        input_image = {}
        extend_input = {}
        if extending:
            if str(extend_video).startswith("gs://"):
                extend_input["video"] = types.Video(uri=str(extend_video), mime_type="video/mp4")
            else:
                extend_input["video"] = types.Video(
                    video_bytes=Path(extend_video).read_bytes(), mime_type="video/mp4",
                )
        elif first_frame:
            input_image = {"image": types.Image.from_file(location=first_frame)}

        # A stable identity excludes the random destination. Reuse the original URI on resume.
        identity = hashlib.sha256(repr((
            self.model, shot_id, dur, aspect_ratio, resolution, generate_audio, seed, prompt,
            negative_prompt, ref_list, extend_video, compression_quality, fps,
            [hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in (first_frame,last_frame) if p]
        )).encode()).hexdigest()
        name = f"veo/{identity}"
        def _submit():
            try:
                return self.client.models.generate_videos(
                    model=self.model, prompt=prompt, config=config, **input_image, **extend_input,
                )
            except Exception as exc:
                if "429" in str(exc) or "resource_exhausted" in str(exc).lower():
                    if ledger:
                        ledger.checkpoint(name, status="retryable")
                    raise
                # No idempotency token is available. A transport failure can hide a successful POST.
                raise AttemptBlocked("Veo submission failed or uncertain. Reconcile before retry.") from exc

        try:
            prior = ledger.operation(name) if ledger else None
            if prior and prior.get("artifact_uri"):
                return GenerationJob(job_id=identity, prompt=prompt, duration=dur, project_id=project_id, shot_id=shot_id, status="completed",
                                     artifact_uri=prior["artifact_uri"])
            if prior and prior.get("operation_id"):
                op = types.GenerateVideosOperation(name=prior["operation_id"])
                output_uri = prior["output_uri"]
            else:
                if prior and prior.get("status") != "retryable":
                    raise AttemptBlocked("unknown outcome of an earlier Veo submission")
                op = call_with_retry(
                    fn=_submit, provider="veo", model=self.model,
                    operation=f"generate_shot/{shot_id}",
                    before_attempt=(lambda: ledger.reserve("veo", name, dur)) if ledger else before_submit,
                )
                if ledger:
                    if not getattr(op, "name", None):
                        raise AttemptBlocked("Veo operation ID missing. Reconciliation required")
                    ledger.checkpoint(name, status="polling", operation_id=op.name, output_uri=output_uri)
            # An accepted operation can still be billed if polling times out.
            op = self._poll(op, timeout_seconds)
            if not op.done:
                raise RuntimeError("Veo operation timed out")
            err_obj = getattr(op, "error", None)
            if err_obj:
                # err_obj may be a protobuf Status object (with .code) or a plain string.
                # Any non-empty Veo operation error is a definitive generation failure —
                # prefix "400 " so classify_error marks it deterministic (no retry).
                code = getattr(err_obj, "code", None)
                if code is not None and code not in (0,):
                    raise RuntimeError(f"400 Veo operation error: {err_obj}")
                elif code is None and str(err_obj).strip():
                    raise RuntimeError(f"400 Veo operation error: {err_obj}")

            uri = self._extract_uri(op, output_uri, shot_id)
            if not uri or not isinstance(uri, str):
                raise RuntimeError("no video URI returned")
            if ledger:
                ledger.checkpoint(name, status="completed", artifact_uri=uri)
            return GenerationJob(job_id=identity, prompt=prompt, duration=dur, project_id=project_id, shot_id=shot_id,
                                 status="completed", artifact_uri=uri)

        except AttemptBlocked:
            raise
        except RateLimitExhausted as exc:
            return GenerationJob(
                job_id=identity, prompt=prompt, duration=dur,
                project_id=project_id, shot_id=shot_id,
                status="rate_limit_exhausted",
                error=str(exc),
            )
        except RuntimeError as exc:
            return GenerationJob(
                job_id=identity, prompt=prompt, duration=dur,
                project_id=project_id, shot_id=shot_id,
                status="failed",
                error=str(exc),
            )
        except Exception as exc:
            return GenerationJob(
                job_id=identity, prompt=prompt, duration=dur,
                project_id=project_id, shot_id=shot_id,
                status="failed",
                error=str(exc),
            )
