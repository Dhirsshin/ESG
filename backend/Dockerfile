FROM python:3.12-slim

WORKDIR /app
COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend /app/backend
COPY data /app/data
COPY eval /app/eval

WORKDIR /app/backend
ENV DATABASE_PATH=/app/data/esg.db
ENV UPLOAD_DIR=/app/data/uploads
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
