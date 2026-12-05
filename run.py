"""
CampusConnect — run.py

Development entry point.
Usage:
    python run.py

For production, use a WSGI server (gunicorn, uWSGI) and never this script.
"""

import os
from dotenv import load_dotenv

load_dotenv()

from app import create_app  # noqa: E402

app = create_app()

if __name__ == "__main__":
    debug = os.environ.get("FLASK_ENV", "development") == "development"
    app.run(
        host="127.0.0.1",
        port=int(os.environ.get("PORT", 5000)),
        debug=debug,
    )
