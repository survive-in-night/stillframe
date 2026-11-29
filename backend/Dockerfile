FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libvips42 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
ENV PYTHONUNBUFFERED=1 VIPS_CONCURRENCY=1
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","8000","--no-access-log"]
