# Official Playwright image: bundles Chromium + all system deps + matching driver.
FROM mcr.microsoft.com/playwright/python:v1.49.1-jammy

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DOWNLOAD_DIR=/downloads

WORKDIR /app

# ffmpeg: yt-dlp uses it to merge/remux HLS (.m3u8) into MP4.
# aria2: multi-connection downloader for fast direct-file downloads.
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg aria2 \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install chromium

COPY app/ ./app/
COPY static/ ./static/

RUN mkdir -p /downloads

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
