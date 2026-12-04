FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu && pip install --no-cache-dir transformers soundfile jiwer numpy faster-whisper
RUN git clone --depth 1 https://github.com/ggml-org/whisper.cpp /whisper.cpp && git clone --depth 1 https://github.com/openai/whisper /whisper
COPY learn.py /learn.py
ENTRYPOINT ["python", "/learn.py"]
