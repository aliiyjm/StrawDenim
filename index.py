"""Entry point for Vercel: Vercel looks for a file named index.py at the project root
and serves the Flask object called `app`.

On your computer keep using:   python View/MainViews/PY/app.py
"""
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from View.MainViews.PY.app import create_app  # noqa: E402

# Warnings and errors go to the Vercel logs (never to the visitor).
logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

# Built once per Vercel instance: settings come from the Vercel environment variables.
app = create_app()
