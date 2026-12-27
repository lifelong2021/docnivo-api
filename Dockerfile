FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    redis-server curl ca-certificates \
    tesseract-ocr ghostscript qpdf poppler-utils \
    && apt-get install -y --no-install-recommends ocrmypdf tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin tesseract-ocr-guj poppler-utils ghostscript qpdf libreoffice-writer libreoffice-calc libreoffice-impress && rm -rf /var/lib/apt/lists/*

COPY --from=cgr.dev/chainguard/minio:latest /usr/bin/minio /usr/local/bin/minio

WORKDIR /workspace

COPY api/requirements.txt /workspace/api/requirements.txt
COPY worker/requirements.txt /workspace/worker/requirements.txt
RUN pip install --no-cache-dir -r /workspace/api/requirements.txt -r /workspace/worker/requirements.txt packaging && pip install --no-cache-dir --upgrade "redis>=6.1.0" pdf2docx pdfplumber openpyxl python-pptx

COPY api /workspace/api
COPY worker /workspace/worker
COPY start.sh /workspace/start.sh
RUN chmod +x /workspace/start.sh

ENV DATABASE_URL="sqlite:////tmp/docnivo.db" \
    REDIS_URL="redis://127.0.0.1:6379/0" \
    S3_ENDPOINT="http://127.0.0.1:9000" \
    S3_ACCESS_KEY="docnivo_admin" \
    S3_SECRET_KEY="docnivo_secret_password" \
    S3_BUCKET="docnivo-files" \
    MAX_FILE_MB="50" \
    MAX_PAGES="500" \
    FILE_TTL_SECONDS="3600"

EXPOSE 10000
CMD ["/workspace/start.sh"]