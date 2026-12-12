"""Tiny JSON disk cache so repeated runs reuse API responses (saves quota, survives API outages)."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any


class DiskCache:
    def __init__(self, root: Path, ttl_seconds: int = 24 * 3600):
        self.root = Path(root)
        self.ttl = ttl_seconds

    def _path(self, namespace: str, key: dict[str, Any]) -> Path:
        digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:24]
        return self.root / namespace / f"{digest}.json"

    def get(self, namespace: str, key: dict[str, Any]) -> Any | None:
        path = self._path(namespace, key)
        if not path.exists():
            return None
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        if time.time() - entry.get("stored_at", 0) > self.ttl:
            return None
        return entry.get("value")

    def set(self, namespace: str, key: dict[str, Any], value: Any) -> None:
        path = self._path(namespace, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stored_at": time.time(), "key": key, "value": value}), encoding="utf-8")
