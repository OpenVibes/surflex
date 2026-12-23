FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SURFLEX_DATA=/data SURFLEX_CACHE=/cache SURFLEX_MEDIA_ROOT=/media SURFLEX_UPLOADS=/uploads \
    HF_HOME=/data/models/hf TORCH_HOME=/data/models/torch
# CUDA builds: faster-whisper (CTranslate2) finds cuBLAS and cuDNN in the pip packages torch brings
ENV LD_LIBRARY_PATH=/usr/local/lib/python3.13/site-packages/nvidia/cublas/lib:/usr/local/lib/python3.13/site-packages/nvidia/cudnn/lib
# CPU wheels by default (small). For an NVIDIA GPU build with
#   --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu128   (see server/docker-compose.gpu.yml)
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch torchvision --index-url "$TORCH_INDEX"
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn[standard]>=0.30" "pydantic>=2.7" "pillow>=10" "pillow-heif>=0.18" \
      "numpy>=1.26" "guessit>=3.8" "segno>=1.6" "open_clip_torch>=2.24" "faster-whisper>=1.0" "pytest>=8" "httpx>=0.27"
RUN pip install --no-cache-dir "mcp>=1.12,<2"
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY surflex ./surflex
COPY tests ./tests
RUN pip install --no-cache-dir --no-deps . \
 && useradd --uid 1000 --create-home surflex \
 && mkdir -p /data /cache /uploads /media && chown surflex /data /cache /uploads
USER surflex
EXPOSE 8830
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/api/v1/health' % os.environ.get('SURFLEX_PORT','8830'))"
CMD ["sh", "-c", "exec surflex serve --host ${SURFLEX_BIND:-0.0.0.0} --port ${SURFLEX_PORT:-8830}"]
