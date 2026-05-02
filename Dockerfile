FROM python:3.13-alpine

# Run as a non-root user.
RUN addgroup -S app && adduser -S app -G app

WORKDIR /app

# No external deps — script uses stdlib only.
COPY watcher.py /app/watcher.py
RUN chmod +x /app/watcher.py && chown -R app:app /app

USER app

# Unbuffered stdout so `docker logs` shows output immediately.
ENV PYTHONUNBUFFERED=1

ENTRYPOINT ["python", "/app/watcher.py"]
