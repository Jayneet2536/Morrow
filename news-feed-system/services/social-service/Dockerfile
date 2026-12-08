FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY services/social-service/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY shared ./shared
COPY services/social-service/social_service ./social_service
USER 10001:10001
CMD ["uvicorn", "social_service.main:app", "--host", "0.0.0.0", "--port", "8000"]
