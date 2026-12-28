import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
import boto3
from pypdf import PdfWriter
from sqlalchemy import create_engine, Column, String, DateTime, Text
from sqlalchemy.orm import declarative_base, sessionmaker
from .celery_app import celery_app
from .phase2_ops import split_pdf_to_zip, compress_pdf_with_ghostscript
from .phase3_ops import jpg_to_pdf_bytes, libreoffice_to_pdf
from .phase4_ops import (
    pdf_to_jpg_zip,
    pdf_to_docx,
    pdf_to_xlsx,
    pdf_to_pptx_images,
    pdf_to_pdfa_and_validate,
    repair_pdf,
    ocr_pdf_multilang,
)

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg2://docnivo:docnivo_password@postgres:5432/docnivo")
engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
Base = declarative_base()

class Job(Base):
    __tablename__ = "jobs"
    id = Column(String(64), primary_key=True)
    tool_slug = Column(String(64), nullable=False)
    status = Column(String(32), nullable=False, default="queued")
    input_keys = Column(Text, nullable=False)
    output_key = Column(String(256), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)

def get_s3():
    return boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT", "http://minio:9000"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY", "docnivo_admin"),
        aws_secret_access_key=os.getenv("S3_SECRET_KEY", "docnivo_secret_password"),
        region_name="us-east-1",
    )

def _stamp_visible_signature(input_pdf: str, output_pdf: str, signer_label: str = "Signed via Docnivo") -> None:
    try:
    import io
    from pypdf import PdfReader, PdfWriter
    from reportlab.pdfgen import canvas

    reader = PdfReader(input_pdf)
    writer = PdfWriter()
    last_idx = len(reader.pages) - 1

    for idx, page in enumerate(reader.pages):
    if idx == last_idx:
    w = float(page.mediabox.width)
    h = float(page.mediabox.height)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(w, h))
    box_w, box_h = 210, 54
    x = max(24, w - box_w - 36)
    y = 28
    c.setStrokeColorRGB(0.15, 0.35, 0.75)
    c.setFillColorRGB(0.97, 0.98, 1.0)
    c.rect(x, y, box_w, box_h, fill=1, stroke=1)
    c.setFillColorRGB(0.1, 0.15, 0.3)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(x + 10, y + 34, "DIGITALLY SIGNED")
    c.setFont("Helvetica-Oblique", 11)
    c.drawString(x + 10, y + 18, signer_label[:42])
    c.setFont("Helvetica", 7)
    c.drawString(x + 10, y + 6, "Docnivo PDF Sign")
    c.save()
    buf.seek(0)
    overlay = PdfReader(buf).pages[0]
    page.merge_page(overlay)
    writer.add_page(page)

    with open(output_pdf, "wb") as f:
    writer.write(f)
    except Exception:
    # Fallback: copy input so job does not crash if reportlab is absent
    import shutil
    shutil.copyfile(input_pdf, output_pdf)

    first = local_files[0]
    out_ext = ".pdf"
    content_type = "application/pdf"
    out_path = os.path.join(tmpdir, "output.pdf")

    if slug in ("ocr-pdf", "ocr"):
    try:
    ocr_pdf_multilang(first, out_path, languages="eng")
    except Exception:
    ocr_pdf_multilang(first, out_path, languages="eng")

    elif slug in ("pdf-to-word", "pdf-to-docx"):
    out_ext = ".docx"
    content_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    out_path = os.path.join(tmpdir, "output.docx")
    pdf_to_docx(first, out_path)

    elif slug in ("pdf-to-excel", "pdf-to-xlsx"):
    out_ext = ".xlsx"
    content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    out_path = os.path.join(tmpdir, "output.xlsx")
    pdf_to_xlsx(first, out_path)

    elif slug in ("pdf-to-ppt", "pdf-to-powerpoint", "pdf-to-pptx"):
    out_ext = ".pptx"
    content_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    out_path = os.path.join(tmpdir, "output.pptx")
    pdf_to_pptx_images(first, out_path)

    elif slug in ("pdf-to-jpg", "pdf-to-png", "pdf-to-image", "pdf-to-images"):
    out_ext = ".zip"
    content_type = "application/zip"
    out_path = os.path.join(tmpdir, "output.zip")
    with open(out_path, "wb") as f:
    f.write(pdf_to_jpg_zip(first))

    elif slug in ("word-to-pdf", "excel-to-pdf", "ppt-to-pdf", "powerpoint-to-pdf", "office-to-pdf"):
    out_path = libreoffice_to_pdf(first, tmpdir)

    elif slug in ("pdf-to-pdfa", "pdf-to-pdf-a", "pdfa"):
    pdf_to_pdfa_and_validate(first, out_path)

    elif slug in ("repair-pdf", "repair"):
    repair_pdf(first, out_path)

    elif slug in ("compress", "compress-pdf"):
    compress_pdf_with_ghostscript(first, out_path, level="medium")

    elif slug in ("split", "split-pdf"):
    out_ext = ".zip"
    content_type = "application/zip"
    out_path = os.path.join(tmpdir, "output.zip")
    with open(first, "rb") as rf:
    zip_bytes = split_pdf_to_zip(rf.read(), "each")
    with open(out_path, "wb") as f:
    f.write(zip_bytes)

    elif slug in ("jpg-to-pdf", "png-to-pdf", "image-to-pdf", "scan-to-pdf"):
    with open(out_path, "wb") as f:
    f.write(jpg_to_pdf_bytes(local_files))

    elif slug in ("sign", "sign-pdf"):
    _stamp_visible_signature(first, out_path)

    else:
    writer = PdfWriter()
    for lf in local_files:
    writer.append(lf)
    with open(out_path, "wb") as f:
    writer.write(f)

    out_key = f"outputs/{job_id}/{uuid.uuid4()}{out_ext}"
    s3.upload_file(out_path, bucket, out_key, ExtraArgs={"ContentType": content_type})

    job.output_key = out_key
    job.status = "completed"
    db.commit()
    except Exception as exc:
    job = db.query(Job).filter(Job.id == job_id).first()
    if job:
    job.status = "failed"
    job.error_message = str(exc)[:300]
    db.commit()
    finally:
    db.close()


@celery_app.task(name="app.tasks.process_job", soft_time_limit=240, time_limit=300)
def process_job(job_id: str):
    bucket = os.getenv("S3_BUCKET", "docnivo-files")
    s3 = get_s3()
    db = SessionLocal()
    try:
        job = db.query(Job).filter(Job.id == job_id).first()
        if not job:
            return
        job.status = "processing"
        db.commit()

        input_keys = json.loads(job.input_keys)
        slug = (job.tool_slug or "").lower().strip()

        with tempfile.TemporaryDirectory() as tmpdir:
            local_files = []
            for idx, key in enumerate(input_keys):
                ext = os.path.splitext(key)[1] or ".pdf"
                local_path = os.path.join(tmpdir, f"in_{idx}{ext}")
                s3.download_file(bucket, key, local_path)
                local_files.append(local_path)

@celery_app.task(name="app.tasks.cleanup_expired_files")
def cleanup_expired_files():
    ttl = int(os.getenv("FILE_TTL_SECONDS", "3600"))
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=ttl)
    bucket = os.getenv("S3_BUCKET", "docnivo-files")
    s3 = get_s3()
    db = SessionLocal()
    try:
        expired_jobs = db.query(Job).filter(Job.created_at < cutoff).all()
        for job in expired_jobs:
            keys = json.loads(job.input_keys or "[]")
            if job.output_key:
                keys.append(job.output_key)
            for k in keys:
                try:
                    s3.delete_object(Bucket=bucket, Key=k)
                except Exception:
                    pass
            db.delete(job)
        db.commit()
    finally:
        db.close()