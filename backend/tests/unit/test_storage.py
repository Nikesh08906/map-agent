from __future__ import annotations

from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from app.storage.base import ObjectNotFoundError, StorageError
from app.storage.local import LocalObjectStore
from app.storage.s3 import S3ObjectStore


async def roundtrip(store: LocalObjectStore | S3ObjectStore, tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.write_bytes(b"x" * 3_000_000)
    await store.put_file("users/u/files/1", source, "application/octet-stream")
    await store.put_bytes("users/u/derived/1/text.txt", b"hello", "text/plain")
    assert await store.exists("users/u/files/1")
    streamed = b"".join([chunk async for chunk in store.stream("users/u/files/1")])
    assert streamed == source.read_bytes()
    target = tmp_path / "dst"
    await store.download_to("users/u/derived/1/text.txt", target)
    assert target.read_bytes() == b"hello"
    await store.delete("users/u/files/1")
    assert not await store.exists("users/u/files/1")
    with pytest.raises(ObjectNotFoundError):
        await store.download_to("users/u/files/1", target)


async def test_local_store_roundtrip(tmp_path: Path) -> None:
    await roundtrip(LocalObjectStore(tmp_path / "root"), tmp_path)


async def test_local_store_rejects_path_traversal(tmp_path: Path) -> None:
    store = LocalObjectStore(tmp_path / "root")
    with pytest.raises(StorageError):
        await store.put_bytes("../escape", b"x", "text/plain")


async def test_s3_store_roundtrip_against_moto(tmp_path: Path) -> None:
    """Mocked S3 (moto). Proves request shapes, not a live Supabase/S3 integration."""
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="map-test")
        store = S3ObjectStore(
            bucket="map-test",
            region="us-east-1",
            endpoint_url=None,
            access_key_id=None,
            secret_access_key=None,
            client=client,
        )
        await store.ping()
        await roundtrip(store, tmp_path)
