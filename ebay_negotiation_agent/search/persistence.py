"""SQLite persistence for search context that needs later retrying."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .models import SearchRequest


@dataclass(frozen=True)
class NoMatchQuery:
    id: int
    text_description: str | None
    image_base64: str | None
    size: str
    postal_code: str
    category_id: str
    created_at: str
    request_context: dict[str, object]


class NoMatchQueryStore:
    """Persist no-match search context without scheduling autonomous retries."""

    def __init__(self, database_path: str | Path = "search.sqlite3") -> None:
        self.database_path = str(database_path)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS no_match_queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text_description TEXT,
                    image_base64 TEXT,
                    size TEXT NOT NULL,
                    postal_code TEXT NOT NULL,
                    category_id TEXT NOT NULL,
                    request_context_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(no_match_queries)")
            }
            if "request_context_json" not in columns:
                connection.execute(
                    "ALTER TABLE no_match_queries ADD COLUMN "
                    "request_context_json TEXT NOT NULL DEFAULT '{}'"
                )

    def record(self, request: SearchRequest) -> int:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO no_match_queries
                    (text_description, image_base64, size, postal_code, category_id, request_context_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    request.text_description,
                    request.image_base64,
                    request.size,
                    request.postal_code,
                    request.category_id,
                    json.dumps(
                        {
                            "brand": request.brand,
                            "color": request.color,
                            "condition": request.condition,
                            "gender": request.gender,
                            "size_system": request.size_system,
                            "keywords": list(request.keywords),
                            "limit": request.limit,
                        },
                        sort_keys=True,
                    ),
                ),
            )
            return int(cursor.lastrowid)

    def list(self) -> list[NoMatchQuery]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id, text_description, image_base64, size, postal_code, category_id, created_at, "
                "request_context_json "
                "FROM no_match_queries ORDER BY id"
            ).fetchall()
        records = []
        for row in rows:
            values = dict(row)
            values["request_context"] = json.loads(values.pop("request_context_json") or "{}")
            records.append(NoMatchQuery(**values))
        return records
