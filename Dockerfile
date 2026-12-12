FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    BIO_MODEL_THREADS=1 \
    PORT=10000

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the bio model (all-MiniLM-L6-v2, ONNX, ~90MB) into the image so startup needs no download
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2', cache_dir='/app/.cache/fastembed')"
ENV HF_HUB_OFFLINE=1

COPY . .

# production/settings.yaml logs to production/logs/app.log; the dir is gitignored,
# so create it or logging.FileHandler crashes at import.
RUN mkdir -p production/logs && useradd -m -u 1000 user && chown -R user:user /app
USER user

EXPOSE 10000
# 1 worker: each worker loads its own copy of the model. Render sets $PORT.
CMD exec gunicorn api_server:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120
