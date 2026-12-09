"""Authenticated asynchronous promotional video API."""
from hmac import compare_digest
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from vidgen.config import settings
from vidgen.promo.brief import Brief, api_asset_reference
from vidgen.promo.jobs import backend

app = FastAPI(title="Promotional Video Agent", version="6.0.0")
bearer = HTTPBearer(auto_error=False)


def authenticate(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> None:
    key = settings.VIDGEN_API_KEY
    if not key:
        raise HTTPException(503, "API authentication is not configured")
    if credentials is None or not compare_digest(credentials.credentials.encode(), key.encode()):
        raise HTTPException(401, "Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": [
        {name: failure[name] for name in ("loc", "msg", "type")} for failure in exc.errors()
    ]})


@app.get("/health")
def health():
    return {"status": "healthy", "mode": "production" if settings.is_production else "simulation"}


@app.post("/generate", status_code=202, dependencies=[Depends(authenticate)])
def start_job(brief: Brief, response: Response):
    values = (brief.logo, *brief.images, *brief.clips)
    if not all(map(api_asset_reference, values)):
        raise HTTPException(422, "Media must be base64 data URLs or gs://<configured-bucket>/inputs/ URIs")
    if sum(map(len, values)) > 18 * 1024 * 1024:
        raise HTTPException(413, "Inline media exceeds 18 MiB. Use GCS input URIs for larger briefs.")
    job_id = str(uuid4())
    try:
        jobs = backend()
        admitted = jobs.admit()
        if admitted:
            jobs.submit(job_id, brief)
    except Exception as exc:
        raise HTTPException(503, "Job submission is unavailable") from exc
    if not admitted:
        raise HTTPException(429, "Submission rate or queue limit reached", headers={"Retry-After": "60"})
    response.headers["Location"] = f"/jobs/{job_id}"
    return {"job_id": job_id, "status": "queued", "status_url": f"/jobs/{job_id}"}


@app.get("/jobs/{job_id}", dependencies=[Depends(authenticate)])
def job_status(job_id: UUID):
    state = backend().status(str(job_id))
    if state is None:
        raise HTTPException(404, "Job not found")
    return {"job_id": str(job_id), **state}


@app.get("/jobs/{job_id}/files/{name}", dependencies=[Depends(authenticate)])
def download(job_id: UUID, name: str):
    jobs = backend()
    state = jobs.status(str(job_id))
    path = jobs.local_file(str(job_id), name, state)
    if path is None or not Path(path).is_file():
        raise HTTPException(404, "Artifact not found")
    return FileResponse(path, filename=name)
