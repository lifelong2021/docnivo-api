import json
import os
import uuid
from io import BytesIO
from typing import List, Optional
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from contextlib import asynccontextmanager
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pypdf import PdfReader
from celery import Celery

from .registry import TOOL_REGISTRY
from .storage import Base, Job, SessionLocal, engine, ensure_bucket, get_s3

Base.metadata.create_all(bind=engine)

@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        ensure_bucket()
    except Exception as exc:
        print(f"Startup bucket check skipped: {exc}")
    yield

app = FastAPI(title="Docnivo API", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)

celery_client = Celery("docnivo", broker=os.getenv("REDIS_URL", "redis://redis:6379/0"))

def list_tools():
    return [t.__dict__ for t in TOOL_REGISTRY.values()]

def validate_upload_bytes(data: bytes, spec, tool: str):
    if len(data) > spec.max_file_mb * 1024 * 1024:
        raise HTTPException(status_code=400, detail=f"File exceeds {spec.max_file_mb}MB limit.")
    is_pdf_only = spec.accepted_types == ("application/pdf",)
    if not is_pdf_only:
        return
    if tool in ("repair-pdf", "repair"):
        return
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file content.")
    if tool in ("unlock", "unlock-pdf"):
        return
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise HTTPException(status_code=400, detail="Encrypted PDFs are not supported for this tool.")
        if len(reader.pages) > spec.max_pages:
            raise HTTPException(status_code=400, detail=f"PDF exceeds {spec.max_pages} page limit.")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Corrupt or unreadable PDF file.")

def _to_float(v, d=0.0):
    try:
        return float(str(v).strip().rstrip("%pxptmm "))
    except Exception:
        return float(d)


def _normalize_tool_options(tool, raw):
    if not raw or not str(raw).strip():
        return {}
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise HTTPException(status_code=400, detail="options must be a JSON object")
    if tool in ("crop-pdf", "crop"):
        m = obj.get("marginsPt") or obj.get("margins") or {}
        obj["marginsTuple"] = (
            _to_float(m.get("left", 18.0), 18.0),
            _to_float(m.get("bottom", 18.0), 18.0),
            _to_float(m.get("right", 18.0), 18.0),
            _to_float(m.get("top", 18.0), 18.0),
        )
    return obj


@app.post("/api/jobs/upload")
async def create_job(tool: str = Form(...), files: List[UploadFile] = File(...), options: Optional[str] = Form(default=None)):
    spec = TOOL_REGISTRY.get(tool)
    if not spec:
        raise HTTPException(status_code=404, detail="Unknown tool.")
    if len(files) < 2 and tool == "merge":
        raise HTTPException(status_code=400, detail="Upload at least 2 PDF files to merge.")

    bucket = ensure_bucket()
    s3 = get_s3()
    job_id = str(uuid.uuid4())
    input_keys = []

    for upload in files:
        content = await upload.read()
        validate_upload_bytes(content, spec, tool)
        raw_ext = os.path.splitext(upload.filename or "")[1].lower()
        ext = raw_ext if raw_ext and len(raw_ext) <= 10 else (".pdf" if spec.accepted_types == ("application/pdf",) else ".bin")
        ctype = upload.content_type or "application/octet-stream"
        key = f"uploads/{job_id}/{uuid.uuid4()}{ext}"
        s3.put_object(Bucket=bucket, Key=key, Body=content, ContentType=ctype)
        input_keys.append(key)

    if options and options.strip():
        parsed_options = _normalize_tool_options(tool, options)
        s3.put_object(
            Bucket=bucket,
            Key=f"uploads/{job_id}/options.json",
            Body=json.dumps(parsed_options).encode("utf-8"),
            ContentType="application/json",
        )

    db = SessionLocal()
    try:
        job = Job(id=job_id, tool_slug=tool, status="queued", input_keys=json.dumps(input_keys))
        db.add(job)
        db.commit()
    finally:
        db.close()

    celery_client.send_task("app.tasks.process_job", args=[job_id])
    return {"job_id": job_id, "status": "queued"}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        return {
            "job_id": job.id,
            "tool": job.tool_slug,
            "status": job.status,
            "error": job.error_message,
            "download_ready": job.status == "completed" and bool(job.output_key),
        }
    finally:
        db.close()

@app.get("/api/jobs/{job_id}/download")
def download_job(job_id: str):
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job or job.status != "completed" or not job.output_key:
            raise HTTPException(status_code=404, detail="Output not ready.")
        bucket = os.getenv("S3_BUCKET", "docnivo-files")
        s3 = get_s3()
        obj = s3.get_object(Bucket=bucket, Key=job.output_key)
        ext = os.path.splitext(job.output_key)[1].lower() or ".pdf"
        mime_map = {
            ".pdf": "application/pdf",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            ".zip": "application/zip",
        }
        return StreamingResponse(
            obj["Body"],
            media_type=mime_map.get(ext, "application/octet-stream"),
            headers={"Content-Disposition": f'attachment; filename="docnivo-{job.tool_slug}{ext}"'},
        )
    finally:
        db.close()

from .routes_ai import router as ai_router
app.include_router(ai_router)

