"""Load optional local settings before importing application services."""
import json
import os
from pathlib import Path


def load_local_settings():
    path = Path(__file__).resolve().parents[1] / '.env.local.json'
    if not path.is_file():
        return
    settings = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(settings, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in settings.items()
    ):
        raise ValueError('Local settings must contain string keys and values.')
    for key, value in settings.items():
        os.environ.setdefault(key, value)
