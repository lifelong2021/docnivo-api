#!/bin/sh
set -e

mkdir -p /tmp/minio_data /tmp/redis_data

redis-server --dir /tmp/redis_data --maxmemory 32mb --maxmemory-policy allkeys-lru --daemonize yes

MINIO_ROOT_USER="$S3_ACCESS_KEY" MINIO_ROOT_PASSWORD="$S3_SECRET_KEY" \
  minio server /tmp/minio_data --address 127.0.0.1:9000 --console-address 127.0.0.1:9001 &

sleep 2

(cd /workspace/worker && celery -A app.celery_app worker --loglevel=info --concurrency=1) &
(cd /workspace/worker && celery -A app.celery_app beat --loglevel=info --schedule=/tmp/celerybeat-schedule) &

cd /workspace/api
PYTHONPATH="/workspace:/workspace/api" exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-10000}"