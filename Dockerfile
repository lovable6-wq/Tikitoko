
FROM mcr.microsoft.com/playwright/python:v1.66.1-jammy

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Clonar universal-captcha-solver (hisigma) y Thuonga001
RUN git clone https://github.com/hisigma/universal-captcha-solver.git /opt/universal && \
    pip install --no-cache-dir -r /opt/universal/requirements.txt || true
RUN git clone https://github.com/Thuonga001/Tiktok_captcha.git /opt/thuonga && \
    pip install --no-cache-dir -r /opt/thuonga/requirements.txt || true

COPY . .

ENV PORT=8000
EXPOSE 8000

# Arrancar servidores de solvers en segundo plano y luego uvicorn
CMD ["sh", "-c", "cd /opt/universal && python server.py & cd /opt/thuonga && python server.py & uvicorn server:app --host 0.0.0.0 --port ${PORT}"]
