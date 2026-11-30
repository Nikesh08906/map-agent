from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.core.states import ScanStatus
from app.workers.file_processor import FileProcessor
from tests.conftest import Account, SignUp, upload
from tests.fixtures.samples import CSV_BYTES, docx_bytes, pdf_bytes, xlsx_bytes, zip_bytes

FILES = "/api/v1/files"


async def drain(processor: FileProcessor) -> int:
    count = 0
    while await processor.process_next():
        count += 1
    return count


async def get_file(account: Account, file_id: str) -> dict[str, object]:
    r = await account.client.get(f"{FILES}/{file_id}", headers=account.auth)
    assert r.status_code == 200, r.text
    return dict(r.json())


async def test_upload_process_and_download_pdf(sign_up: SignUp, processor: FileProcessor) -> None:
    account = await sign_up()
    data = pdf_bytes("Revenue grew 14 percent")
    r = await upload(account, "../../Q3 report.pdf", data)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["original_name"] == "Q3 report.pdf"
    assert body["status"] == "UPLOADED"
    assert body["detected_type"] == "PDF"
    assert body["sha256"] == hashlib.sha256(data).hexdigest()

    assert await drain(processor) == 1
    file = await get_file(account, body["id"])
    assert file["status"] == "READY"
    assert file["scan_status"] == "NOT_SCANNED"  # no scanner configured: never claimed clean
    assert file["metadata"]["pages"] == 1  # type: ignore[index]

    r = await account.client.get(f"{FILES}/{body['id']}/content", headers=account.auth)
    assert r.status_code == 200
    assert r.content == data
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment;")


async def test_processed_text_is_searchable(sign_up: SignUp, processor: FileProcessor) -> None:
    account = await sign_up()
    await upload(account, "memo.docx", docx_bytes())
    await upload(account, "sales.xlsx", xlsx_bytes())
    await drain(processor)
    r = await account.client.get(FILES, headers=account.auth, params={"q": "deliveries"})
    names = [f["original_name"] for f in r.json()["items"]]
    assert names == ["memo.docx"]
    r = await account.client.get(FILES, headers=account.auth, params={"type": "XLSX"})
    assert [f["original_name"] for f in r.json()["items"]] == ["sales.xlsx"]


async def test_rejects_unsupported_and_spoofed_files(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await upload(account, "tool.exe", b"MZ\x90\x00")
    assert r.status_code == 415
    assert r.json()["code"] == "unsupported_media_type"
    r = await upload(account, "invoice.pdf", b"<script>alert(1)</script>")
    assert r.status_code == 415
    assert "do not match" in r.json()["detail"]


async def test_rejects_unsafe_archives_at_upload(sign_up: SignUp) -> None:
    account = await sign_up()
    r = await upload(account, "bad.zip", zip_bytes({"../../etc/cron.d/x": b"x"}))
    assert r.status_code == 422
    assert r.json()["code"] == "unsafe_archive"


async def test_zip_members_become_files(sign_up: SignUp, processor: FileProcessor) -> None:
    account = await sign_up()
    archive = zip_bytes({"data/sales.csv": CSV_BYTES, "readme.txt": b"hello", "tool.exe": b"MZ"})
    r = await upload(account, "bundle.zip", archive)
    assert r.status_code == 201
    await drain(processor)  # the zip, then its two extracted members
    zip_file = await get_file(account, r.json()["id"])
    assert zip_file["status"] == "READY"
    meta = zip_file["metadata"]
    assert meta["extracted"] == 2 and meta["skipped"] == 1  # type: ignore[index]
    listing = (await account.client.get(FILES, headers=account.auth)).json()["items"]
    children = [f for f in listing if f["parent_file_id"] == r.json()["id"]]
    assert sorted(f["original_name"] for f in children) == ["readme.txt", "sales.csv"]
    assert all(f["status"] == "READY" for f in children)


async def test_corrupted_file_fails_with_clear_error(
    sign_up: SignUp, processor: FileProcessor
) -> None:
    account = await sign_up()
    r = await upload(account, "broken.pdf", b"%PDF-1.4 truncated nonsense")
    await drain(processor)
    file = await get_file(account, r.json()["id"])
    assert file["status"] == "FAILED"
    assert file["error"] == {
        "code": "corrupted_file",
        "message": "The PDF could not be read; it may be damaged.",
    }


async def test_infected_file_is_rejected_and_not_downloadable(
    sign_up: SignUp, processor: FileProcessor
) -> None:
    class InfectedScanner:
        async def scan(self, path: Path) -> tuple[ScanStatus, str | None]:
            return ScanStatus.INFECTED, "Eicar-Test-Signature"

    processor.scanner = InfectedScanner()
    account = await sign_up()
    r = await upload(account, "eicar.txt", b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR")
    await drain(processor)
    file = await get_file(account, r.json()["id"])
    assert (file["status"], file["scan_status"]) == ("REJECTED", "INFECTED")
    r = await account.client.get(f"{FILES}/{file['id']}/content", headers=account.auth)
    assert r.status_code == 409


async def test_crashed_processing_is_retried_then_failed(
    sign_up: SignUp, processor: FileProcessor, db: AsyncEngine
) -> None:
    account = await sign_up()
    r = await upload(account, "notes.txt", b"hello")
    file_id = r.json()["id"]
    # Simulate a worker that claimed the file and died: lease already expired, attempts used.
    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        await conn.execute(
            text(
                "UPDATE files SET status = 'PROCESSING', lease_owner = 'dead-worker', "
                "lease_expires_at = now() - interval '1 minute', processing_attempts = 1"
            )
        )
    await drain(processor)
    assert (await get_file(account, file_id))["status"] == "READY"  # reclaimed and finished

    async with db.begin() as conn:
        await conn.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))
        await conn.execute(
            text(
                "UPDATE files SET status = 'PROCESSING', lease_owner = 'dead-worker', "
                "lease_expires_at = now() - interval '1 minute', processing_attempts = 3"
            )
        )
    await drain(processor)
    file = await get_file(account, file_id)
    assert file["status"] == "FAILED"
    assert file["error"]["code"] == "processing_failed"  # type: ignore[index]


async def test_upload_size_limit(sign_up: SignUp, settings: Settings) -> None:
    del settings
    account = await sign_up()
    state = account.app.state
    state.settings = state.settings.model_copy(update={"max_upload_bytes": 1024})
    r = await upload(account, "big.txt", b"a" * 5000)
    assert r.status_code == 413
    assert r.json()["code"] == "payload_too_large"


async def test_storage_quota(sign_up: SignUp) -> None:
    account = await sign_up()
    state = account.app.state
    state.settings = state.settings.model_copy(update={"user_storage_quota_bytes": 1500})
    assert (await upload(account, "a.txt", b"a" * 1000)).status_code == 201
    r = await upload(account, "b.txt", b"b" * 1000)
    assert r.status_code == 409
    assert r.json()["code"] == "quota_exceeded"


async def test_json_body_size_limit(api: httpx.AsyncClient) -> None:
    r = await api.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * 2_000_000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert r.status_code == 413


async def test_delete_file(sign_up: SignUp) -> None:
    account = await sign_up()
    file_id = (await upload(account, "a.txt", b"hello")).json()["id"]
    r = await account.client.delete(f"{FILES}/{file_id}", headers=account.auth)
    assert r.status_code == 204
    r = await account.client.get(f"{FILES}/{file_id}", headers=account.auth)
    assert r.status_code == 404


async def test_supported_types_listing(api: httpx.AsyncClient) -> None:
    r = await api.get(f"{FILES}/supported-types")
    assert r.status_code == 200
    types = {t["type"] for t in r.json()["types"]}
    assert {"PDF", "DOCX", "CSV", "XLSX", "JSON", "IMAGE", "ZIP", "SOURCE_CODE"} <= types


@pytest.mark.parametrize("limit", [1])
async def test_file_list_pagination(sign_up: SignUp, limit: int) -> None:
    account = await sign_up()
    for i in range(3):
        await upload(account, f"f{i}.txt", b"x")
    seen: list[str] = []
    cursor = None
    while True:
        params: dict[str, object] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        page = (await account.client.get(FILES, headers=account.auth, params=params)).json()
        seen += [f["original_name"] for f in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == ["f2.txt", "f1.txt", "f0.txt"]
    r = await account.client.get(FILES, headers=account.auth, params={"cursor": "garbage!"})
    assert r.status_code == 400
