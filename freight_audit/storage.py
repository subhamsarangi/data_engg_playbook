"""Tiny storage abstraction: the same code runs against a local folder or ADLS/Blob.

Paths look like "<container>/<blob path>", e.g. "bronze/invoices/swiftfreight/inv1.csv".

* LocalStore     -> ./.local_lake/<container>/<path>   (tests, local dev)
* AzureBlobStore -> uses DefaultAzureCredential, i.e. the Function App's *managed
                    identity* in Azure, or your `az login` locally. No keys anywhere.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
from typing import Protocol

import pyarrow as pa
import pyarrow.parquet as pq


class Store(Protocol):
    def exists(self, path: str) -> bool: ...
    def read_bytes(self, path: str) -> bytes: ...
    def write_bytes(self, path: str, data: bytes) -> None: ...
    def list(self, prefix: str) -> list[str]: ...


class LocalStore:
    def __init__(self, root: str | os.PathLike = ".local_lake"):
        self.root = Path(root)

    def _p(self, path: str) -> Path:
        return self.root / path

    def exists(self, path: str) -> bool:
        return self._p(path).is_file()

    def read_bytes(self, path: str) -> bytes:
        return self._p(path).read_bytes()

    def write_bytes(self, path: str, data: bytes) -> None:
        p = self._p(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)  # atomic: readers never see half-written files

    def list(self, prefix: str) -> list[str]:
        base = self._p(prefix)
        if base.is_file():
            return [prefix]
        if not base.exists():
            return []
        return sorted(
            str(p.relative_to(self.root)).replace(os.sep, "/")
            for p in base.rglob("*")
            if p.is_file()
        )


class AzureBlobStore:
    def __init__(self, account_url: str):
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import BlobServiceClient

        self._svc = BlobServiceClient(account_url, credential=DefaultAzureCredential())

    @staticmethod
    def _split(path: str) -> tuple[str, str]:
        container, _, blob = path.partition("/")
        return container, blob

    def _blob(self, path: str):
        c, b = self._split(path)
        return self._svc.get_blob_client(c, b)

    def exists(self, path: str) -> bool:
        return self._blob(path).exists()

    def read_bytes(self, path: str) -> bytes:
        return self._blob(path).download_blob().readall()

    def write_bytes(self, path: str, data: bytes) -> None:
        self._blob(path).upload_blob(data, overwrite=True)

    def list(self, prefix: str) -> list[str]:
        c, p = self._split(prefix)
        cc = self._svc.get_container_client(c)
        return sorted(f"{c}/{b.name}" for b in cc.list_blobs(name_starts_with=p))


def get_store() -> Store:
    account_url = os.environ.get("STORAGE_ACCOUNT_URL")  # https://<acct>.blob.core.windows.net
    if account_url:
        return AzureBlobStore(account_url)
    return LocalStore(os.environ.get("LOCAL_LAKE_DIR", ".local_lake"))


# ---- format helpers -------------------------------------------------------

def read_json(store: Store, path: str):
    return json.loads(store.read_bytes(path))


def write_json(store: Store, path: str, obj) -> None:
    store.write_bytes(path, json.dumps(obj, indent=2, sort_keys=True, default=str).encode())


def write_parquet(store: Store, path: str, rows: list[dict], schema: pa.Schema) -> None:
    table = pa.Table.from_pylist(rows, schema=schema)
    buf = io.BytesIO()
    pq.write_table(table, buf, compression="snappy")
    store.write_bytes(path, buf.getvalue())


def read_parquet(store: Store, path: str) -> list[dict]:
    return pq.read_table(io.BytesIO(store.read_bytes(path))).to_pylist()


def read_parquet_dir(store: Store, prefix: str) -> list[dict]:
    rows: list[dict] = []
    for p in store.list(prefix):
        if p.endswith(".parquet"):
            rows.extend(read_parquet(store, p))
    return rows
