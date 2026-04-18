FROM python:3.11-slim

WORKDIR /app

# Зависимости
RUN apt-get update && apt-get install -y \
    gcc \
    g++ \
    libffi-dev \
    libssl-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Не запускать от root
RUN useradd -m bot && chown -R bot:bot /app
USER bot

CMD ["python", "main.py"]