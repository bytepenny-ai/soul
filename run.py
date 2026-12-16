"""Starts Soul: .venv/bin/python run.py (settings: SOUL_* variables, app/config.py)."""

import uvicorn

from app.config import Settings

if __name__ == "__main__":
    settings = Settings()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, proxy_headers=True)
