FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY README.md LICENSE DISCLOSURE.md ./
ENV PORT=8711
ENV PYTHONUNBUFFERED=1
EXPOSE 8711
RUN useradd -U -u 1000 appuser && chown -R 1000:1000 /app
USER 1000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
