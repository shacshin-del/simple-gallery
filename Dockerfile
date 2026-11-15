FROM python:3.12-alpine

WORKDIR /app

RUN pip install --no-cache-dir Pillow

CMD ["python3", "/app/upload.py"]
