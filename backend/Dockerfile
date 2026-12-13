# syntax=docker/dockerfile:1.7
# VeriGraph API image.
#   PROFILE=ml      (default) CPU torch + bge-small embeddings + DeBERTa NLI, weights baked in
#   PROFILE=offline no model weights: hashing embeddings + lexical NLI (~150 MB image)

ARG PYTHON=3.12

FROM python:${PYTHON}-slim AS build
ARG PROFILE=ml
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY pyproject.toml README.md ./
COPY src ./src
RUN if [ "$PROFILE" = "ml" ]; then \
      pip install torch --index-url https://download.pytorch.org/whl/cpu && pip install ".[ml]"; \
    else pip install . ; fi

FROM python:${PYTHON}-slim AS runtime
ARG PROFILE=ml
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/opt/models \
    VG_ENV=prod \
    VG_LOG_JSON=true \
    VG_DATA_DIR=/app/data \
    VG_CORPUS_DIR=/app/data/corpus \
    VG_INDEX_DIR=/tmp/verigraph/index \
    VG_EVAL_DIR=/app/evals
RUN useradd --create-home --uid 1000 app
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY data/corpus ./data/corpus
COPY evals ./evals
# bake the model weights into the image so a cold start never downloads them
RUN if [ "$PROFILE" = "ml" ]; then python -c "\
from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('BAAI/bge-small-en-v1.5'); CrossEncoder('cross-encoder/nli-deberta-v3-small')" \
    && chown -R app /opt/models; fi
# "auto" uses the baked models when sentence-transformers is installed (ml), else hashing + lexical
ENV VG_EMBEDDER=auto VG_VERIFIER=auto
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz',timeout=4)"
CMD ["sh", "-c", "uvicorn verigraph.api.app:create_app --factory --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
