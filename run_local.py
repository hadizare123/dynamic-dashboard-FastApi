"""Run the local dashboard with its private, persistent configuration."""
import os
from pathlib import Path

import uvicorn
from app.local_settings import load_local_settings


if __name__ == '__main__':
    root = Path(__file__).resolve().parent
    load_local_settings()
    os.chdir(root)
    uvicorn.run('main:app', host='127.0.0.1', port=8000)
