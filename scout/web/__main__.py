"""python -m scout.web  ->  http://127.0.0.1:8000"""

import logging
import os

import uvicorn

from ..config import quiet_http_logs

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    quiet_http_logs()
    uvicorn.run("scout.web.app:app", host="127.0.0.1", port=int(os.getenv("PORT", "8000")), reload=False)
