FROM mcr.microsoft.com/playwright/python:v1.66.1-jammy

RUN apt-get update && apt-get install -y xvfb && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PORT=8000
EXPOSE 8000

CMD ["sh", "-c", "xvfb-run -a uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000}"]
