from abc import ABC, abstractmethod
from typing import Callable, List
from pydantic import BaseModel


class GenerationJob(BaseModel):
    """Video generation job."""
    project_id: str = ""
    shot_id: str = ""
    job_id: str
    prompt: str
    duration: int
    status: str = "pending"
    artifact_uri: str | None = None
    error: str | None = None


class VideoGenerator(ABC):
    @abstractmethod
    def generate_shot(
        self,
        prompt: str,
        output_uri: str,
        duration: int,
        project_id: str,
        shot_id: str,
        reference_assets: List[dict] | None = None,
        aspect_ratio: str = "16:9",
        generate_audio: bool = False,
        negative_prompt: str = "",
        seed: int | None = None,
        resolution: str = "",
        first_frame: str | None = None,
        before_submit: Callable[[], None] | None = None,
        timeout_seconds: int | None = None,
    ) -> GenerationJob:
        pass


class StorageProvider(ABC):
    @abstractmethod
    def upload(self, local_path: str, remote_path: str) -> str:
        pass

    @abstractmethod
    def download(self, remote_path: str, local_path: str) -> None:
        pass

    @abstractmethod
    def exists(self, remote_path: str) -> bool:
        pass
