FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libsndfile1 ffmpeg build-essential cmake espeak-ng tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# CPU-only torch (the default download includes ~2 GB of GPU libraries this server can never use)
RUN pip install --no-cache-dir torch==2.3.1 torchaudio==2.3.1 --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt
# Japanese speech: the unidic package is only an installer. Without its ~500 MB dictionary MeCab fails to start
# ("Failed initializing MeCab") and every Japanese sentence is silently left out of the spoken reply.
RUN python -m unidic download

COPY . .

RUN mkdir -p /data/chroma

EXPOSE 8000

CMD ["python", "app.py"]
