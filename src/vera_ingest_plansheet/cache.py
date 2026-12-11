"""SQLite cache for VLM responses, keyed by source hash, page, task, and model."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any


class ResponseCache:
    """Stores validated JSON payloads so an unchanged sheet is not sent again."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._path = path
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS responses (
                    cache_key TEXT PRIMARY KEY,
                    payload TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._path)

    @staticmethod
    def make_key(
        *,
        source_hash: str,
        page_number: int,
        task: str,
        prompt_version: str,
        model: str,
        image_bytes: bytes,
        manifest_hash: str = "",
    ) -> str:
        image_hash = hashlib.sha256(image_bytes).hexdigest()
        raw = "|".join(
            (
                source_hash,
                str(page_number),
                task,
                prompt_version,
                model,
                image_hash,
                manifest_hash,
            )
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM responses WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row[0])
        return payload if isinstance(payload, dict) else None

    def put(self, cache_key: str, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, ensure_ascii=False)
        with self._connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO responses (cache_key, payload) VALUES (?, ?)",
                (cache_key, encoded),
            )
