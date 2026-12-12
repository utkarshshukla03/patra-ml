FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_HOME=/app/.cache/huggingface \
    PORT=7860

WORKDIR /app

# CPU-only torch (~200MB) instead of the default CUDA build (~2.5GB)
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu

COPY requirements.txt .
RUN pip install -r requirements.txt

# Bake the sentence-transformer model into the image so cold starts don't download it
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"

COPY . .

# production/settings.yaml logs to production/logs/app.log; the dir is gitignored,
# so create it or logging.FileHandler crashes at import. Run as uid 1000 (required by HF Spaces).
RUN mkdir -p production/logs && useradd -m -u 1000 user && chown -R user:user /app
USER user

EXPOSE 7860
CMD gunicorn api_server:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120
