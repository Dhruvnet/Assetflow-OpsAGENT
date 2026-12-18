FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt requirements-dev.txt requirements-agent.txt ./

RUN pip install --no-cache-dir -r requirements-dev.txt -r requirements-agent.txt

COPY . .
RUN sed -i 's/\r$//' scripts/start.sh

EXPOSE 8000

CMD ["sh", "scripts/start.sh"]