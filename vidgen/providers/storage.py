import shutil
import subprocess
import sys
from pathlib import Path
from google.cloud import storage as gcs
from google.api_core.exceptions import NotFound, PreconditionFailed
from vidgen.providers.base import StorageProvider
from vidgen.config import settings
from vidgen.utils.retry import call_with_retry


def _write_stub_media(local_path: str, ext: str) -> None:
    Path(local_path).parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        Path(local_path).write_bytes(b"mock-media")
        return

    if ext == ".mp4":
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=black:s=1280x720:d=1",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=1",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-movflags", "+faststart", local_path,
        ]
    elif ext in {".m4a", ".mp3", ".wav"}:
        cmd = [
            ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=1",
            "-c:a", {".m4a": "aac", ".mp3": "libmp3lame", ".wav": "pcm_s16le"}[ext],
            "-q:a", "5" if ext == ".mp3" else "8",
            local_path,
        ]
    elif ext == ".srt":
        Path(local_path).write_text("1\n00:00:00,000 --> 00:00:01,000\nmock\n\n")
        return
    else:
        Path(local_path).write_text("mock")
        return

    try:
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except Exception:
        Path(local_path).write_bytes(b"mock-media")


class CloudStorageProvider(StorageProvider):
    def __init__(self) -> None:
        self._client = gcs.Client(project=settings.GOOGLE_CLOUD_PROJECT)

    def _blob(self, remote_path: str):
        if remote_path.startswith("gs://"):
            bucket, name = remote_path[5:].split("/", 1)
        else:
            bucket, name = settings.GCS_BUCKET, remote_path
        return self._client.bucket(bucket).blob(name)

    @staticmethod
    def _call(fn, operation):
        return call_with_retry(fn, "gcs", "storage", operation, max_attempts=3)

    def upload(self, local_path: str, remote_path: str) -> str:
        mime_types = {
            ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
            ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".wav": "audio/wav",
            ".flac": "audio/flac", ".ogg": "audio/ogg",
            ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".webp": "image/webp", ".json": "application/json", ".srt": "application/x-subrip",
            ".txt": "text/plain", ".md": "text/markdown",
        }
        blob = self._blob(remote_path)
        mime = mime_types.get(Path(local_path).suffix.lower(), "application/octet-stream")
        self._call(lambda: blob.upload_from_filename(local_path, content_type=mime, timeout=90, retry=None), "upload")
        return f"gs://{blob.bucket.name}/{blob.name}"

    def download(self, remote_path: str, local_path: str, *, max_bytes: int | None = None) -> None:
        blob = self._blob(remote_path)
        if max_bytes is not None:
            self._call(lambda: blob.reload(timeout=30, retry=None), "metadata")
            if not 0 < blob.size <= max_bytes:
                raise ValueError("GCS asset is empty or exceeds its byte limit")
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        self._call(lambda: blob.download_to_filename(
            local_path, timeout=90, retry=None,
            if_generation_match=blob.generation if max_bytes is not None else None,
        ), "download")

    def exists(self, remote_path: str) -> bool:
        blob = self._blob(remote_path)
        return self._call(lambda: blob.exists(timeout=30, retry=None), "exists")

    def read_state(self, remote_path: str) -> tuple[bytes, int] | None:
        blob = self._blob(remote_path)

        def read():
            try:
                blob.reload(timeout=20, retry=None)
                return blob.download_as_bytes(if_generation_match=blob.generation, timeout=20, retry=None), int(blob.generation)
            except NotFound:
                return None

        return self._call(read, "read_state")

    def write_state(self, remote_path: str, value: bytes, generation: int = 0) -> bool:
        blob = self._blob(remote_path)

        def write():
            try:
                blob.upload_from_string(value, content_type="application/json", if_generation_match=generation,
                                        timeout=20, retry=None)
                return True
            except PreconditionFailed:
                return False

        return self._call(write, "write_state")


class MockStorageProvider(StorageProvider):
    def upload(self, local_path: str, remote_path: str) -> str:
        uri = remote_path if remote_path.startswith("gs://") else f"gs://mock/{remote_path}"
        print(f"[MOCK] upload {local_path} -> {uri}", file=sys.stderr)
        return uri

    def download(self, remote_path: str, local_path: str) -> None:
        ext = Path(local_path).suffix.lower()
        _write_stub_media(local_path, ext)

    def exists(self, remote_path: str) -> bool:
        return True
