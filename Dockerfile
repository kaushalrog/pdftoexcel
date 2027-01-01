FROM node:22-slim AS engines
WORKDIR /build/browser-ocr
COPY browser-ocr/package.json browser-ocr/install.sh ./
RUN npm install --ignore-scripts --no-fund --no-audit && sh install.sh

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    OMP_THREAD_LIMIT=1 \
    OPENBLAS_NUM_THREADS=1 \
    MALLOC_ARENA_MAX=2 \
    PORT=8000

# System deps: Tesseract OCR + Indian roll language packs + OpenCV runtime libs
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-hin \
    tesseract-ocr-tel \
    tesseract-ocr-tam \
    tesseract-ocr-kan \
    tesseract-ocr-mal \
    tesseract-ocr-ben \
    tesseract-ocr-guj \
    tesseract-ocr-mar \
    tesseract-ocr-pan \
    tesseract-ocr-ori \
    libgl1 \
    libglib2.0-0 \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .
COPY --from=engines /build/static/engines static/engines
RUN cp /usr/share/tesseract-ocr/*/tessdata/eng.traineddata static/engines/eng.traineddata && \
    gzip -k static/engines/*.wasm static/engines/eng.traineddata

RUN useradd --create-home converter && mkdir -p uploads jobs_output && chown converter:converter uploads jobs_output
USER converter

EXPOSE 8000

CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000}"]
