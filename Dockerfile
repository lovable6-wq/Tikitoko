FROM mcr.microsoft.com/playwright/python:v1.66.1-jammy

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Clonar Thuonga (TikTok Captcha Solver) en /opt/thuonga
RUN git clone https://github.com/Thuonga001/Tiktok_captcha.git /opt/thuonga || true
RUN if [ -f /opt/thuonga/requirements.txt ]; then pip install --no-cache-dir -r /opt/thuonga/requirements.txt || true; fi

# Clonar universal-captcha-solver si existe (no falla si no)
RUN git clone https://github.com/hisigma/universal-captcha-solver.git /opt/universal || true
RUN if [ -f /opt/universal/requirements.txt ]; then pip install --no-cache-dir -r /opt/universal/requirements.txt || true; fi

COPY . .

ENV PORT=8000
EXPOSE 8000

# Arrancar sidecars en 5001/5002 si existen, luego uvicorn en $PORT
CMD ["sh", "-c", " \
  (if [ -f /opt/thuonga/server.py ]; then cd /opt/thuonga && PORT=5001 python server.py & fi); \
  (if [ -f /opt/universal/server.py ]; then cd /opt/universal && PORT=5002 python server.py & fi); \
  sleep 1; \
  uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000} \
"]
