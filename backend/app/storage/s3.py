"""S3-compatible object store (Supabase Storage S3 protocol, AWS S3, Cloudflare R2, MinIO).

boto3 is synchronous, so calls run in worker threads. Objects are private; the bucket must
not allow public access.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage.base import CHUNK_SIZE, ObjectNotFoundError, StorageError


class S3ObjectStore:
    def __init__(
        self,
        *,
        bucket: str,
        region: str,
        endpoint_url: str | None,
        access_key_id: str | None,
        secret_access_key: str | None,
        client: Any | None = None,
    ) -> None:
        self.bucket = bucket
        self.client = client or boto3.client(
            "s3",
            region_name=region,
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            config=Config(
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
                s3={"addressing_style": "path"},
            ),
        )

    async def _call(self, fn: Any, /, **kwargs: Any) -> Any:
        try:
            return await asyncio.to_thread(fn, **kwargs)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise ObjectNotFoundError(kwargs.get("Key", "")) from exc
            raise StorageError(f"s3 error {code}") from exc
        except BotoCoreError as exc:
            raise StorageError(type(exc).__name__) from exc

    async def put_file(self, key: str, path: Path, content_type: str) -> None:
        def _upload() -> None:
            with path.open("rb") as handle:
                self.client.upload_fileobj(
                    handle, self.bucket, key, ExtraArgs={"ContentType": content_type}
                )

        try:
            await asyncio.to_thread(_upload)
        except (ClientError, BotoCoreError) as exc:
            raise StorageError(type(exc).__name__) from exc

    async def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        await self._call(
            self.client.put_object, Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )

    async def download_to(self, key: str, path: Path) -> None:
        try:
            await asyncio.to_thread(self.client.download_file, self.bucket, key, str(path))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                raise ObjectNotFoundError(key) from exc
            raise StorageError("download failed") from exc

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        response = await self._call(self.client.get_object, Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            while chunk := await asyncio.to_thread(body.read, CHUNK_SIZE):
                yield chunk
        finally:
            body.close()

    async def delete(self, key: str) -> None:
        await self._call(self.client.delete_object, Bucket=self.bucket, Key=key)

    async def exists(self, key: str) -> bool:
        try:
            await self._call(self.client.head_object, Bucket=self.bucket, Key=key)
        except ObjectNotFoundError:
            return False
        return True

    async def ping(self) -> None:
        await self._call(self.client.head_bucket, Bucket=self.bucket)
