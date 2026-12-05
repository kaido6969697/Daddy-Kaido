FROM python:3.11-slim
# Note: FFmpeg not bundled here to keep image small; install if needed via apt.
RUN apt-get update && apt-get install -y ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY . .
RUN pip install -e ".[studio]"
EXPOSE 8765
VOLUME ["/workspace"]
ENV DADDYKAIDO_WORKSPACE=/workspace
CMD ["daddykaido", "studio", "--port", "8765"]
# Studio binds 127.0.0.1 by default; use docker-compose for 127.0.0.1 mapping.
