import os

# Render injects PORT dynamically (default 10000 on Render)
bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"

# Single-worker threaded setup prevents SQLite multi-process lock contention
worker_class = "gthread"
workers = int(os.environ.get("WEB_CONCURRENCY", "1"))
threads = int(os.environ.get("GUNICORN_THREADS", "8"))

timeout = 120
graceful_timeout = 30
keepalive = 5

accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("LOG_LEVEL", "info")
