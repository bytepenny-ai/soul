"""Picks the storage backend from the database URL. A new backend is one more branch here plus its package next to
storage/sql/ (docs/storage.md)."""

from app.storage.ports import Storage


class StorageFactory:
    SQL_SCHEMES = ("mysql", "sqlite", "postgresql")

    @classmethod
    def create(cls, url: str) -> Storage:
        scheme = url.split("+", 1)[0].split(":", 1)[0]
        if scheme in cls.SQL_SCHEMES:
            from app.storage.sql.storage import SqlStorage

            return SqlStorage(url)
        raise ValueError(f"No storage backend for {scheme!r} database URLs")
