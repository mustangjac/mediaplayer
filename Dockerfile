FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY app.py /app/app.py
COPY static /app/static

ENV MEDIA_DIR=/media \
    DATA_DIR=/data \
    HOST=0.0.0.0 \
    PORT=8080

VOLUME ["/media", "/data"]
EXPOSE 8080

CMD ["python", "/app/app.py"]
