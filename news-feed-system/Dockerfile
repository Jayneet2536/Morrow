FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY feed_service ./feed_service
COPY accounts ./accounts
COPY shared ./shared
COPY workers/fanout/fanout_worker ./fanout_worker

USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "feed_service.main:app", "--host", "0.0.0.0", "--port", "8000"]
