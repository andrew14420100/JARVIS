FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt pyproject.toml README.md ./
RUN pip install -r requirements.txt
COPY jarvis ./jarvis
RUN useradd -m jarvis && mkdir -p /app/data && chown -R jarvis /app
USER jarvis
VOLUME ["/app/data"]
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/healthz', timeout=4)"
CMD ["python","-m","jarvis.desktop_app","--headless","--no-browser","--host","0.0.0.0","--port","8765"]
