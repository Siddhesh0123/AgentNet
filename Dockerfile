FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    TOKENIZERS_PARALLELISM=false \
    FASTEMBED_CACHE_PATH=/app/fastembed_cache

WORKDIR /app

COPY backend/ ./backend/
COPY demo_agents/ ./demo_agents/

# Use lightweight ONNX Runtime (fastembed) so all-MiniLM-L6-v2 stays under 512 MB RAM on free tiers.
RUN pip install --no-cache-dir "./backend[lite]" && \
    python -c "from fastembed import TextEmbedding; TextEmbedding(model_name='sentence-transformers/all-MiniLM-L6-v2', cache_dir='/app/fastembed_cache')"

EXPOSE 10000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000} --workers 1"]
