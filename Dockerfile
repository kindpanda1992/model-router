FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

ENV G4F_BASE_URL=http://g4f:8080/v1
ENV MODEL_REFRESH_HOUR=3
ENV FAILURE_THRESHOLD=3
ENV RECOVERY_MINUTES=5

EXPOSE 8888

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8888"]
