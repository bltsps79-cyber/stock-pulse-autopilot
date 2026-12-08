FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static

RUN mkdir -p /app/data && chmod 777 /app/data

ENV PORT=7860
ENV AUTOPILOT_INTERVAL_SECONDS=180
ENV SCAN_INTERVAL_SECONDS=30

EXPOSE 7860

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
