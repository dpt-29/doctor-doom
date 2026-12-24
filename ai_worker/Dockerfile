FROM python:3.12-slim
WORKDIR /app
COPY ai_worker/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY lung_storage.py .
COPY ai_worker/ .
CMD ["celery", "-A", "tasks.celery_app", "worker", "--loglevel=info", "--concurrency=1"]
