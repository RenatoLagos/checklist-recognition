"""End-to-end tests for the M7 scan-pipeline API surface.

Covers the three new endpoints shipped in Phase 3:

* ``POST /api/v1/scans`` — multipart upload + 202 envelope.
* ``GET /api/v1/scans/{id}`` — polling envelope (status, raw_cv, error).
* ``PATCH /api/v1/scans/{id}/confirm`` — user confirms CV results and
  the router writes ``item_results`` UPSERT-style.

Test strategy
-------------

Mock pattern decision (per task 3.7): we use **direct task invocation**
to drive the BackgroundTask. Each test that needs the CV pipeline to
have run calls ``await process_scan_task(scan_id)`` directly after
hitting POST /scans. The alternative — overriding FastAPI's
``BackgroundTasks`` to run synchronously — is more invasive (requires
a custom dependency override that monkeys with FastAPI internals) and
buys us nothing for the assertions we care about. Direct invocation:

* Keeps the upload endpoint test focused on the HTTP envelope (202
  body, file on disk, row inserted) without coupling it to CV results.
* Lets us mock ``scan_engine.process_scan`` at a single seam
  (``daymark_api.scan_processor.process_scan``) and assert on
  post-processing state independently.
* Mirrors the M5 ``mock_render`` fixture pattern (monkeypatch the
  module-level seam, drive the side effect from the test body).

Mocking ``scan_engine.process_scan`` returns a synthetic
:class:`daymark_scan_engine.ScanResult` so we don't need real photos
or pyzbar/cv2 wiring inside the API test container — the CV pipeline
itself is exercised by the scan_engine package's own test suite.

Image fixtures use a 1-pixel solid JPEG synthesized via Pillow at test
collection time. Magic bytes are real (Pillow writes a valid JPEG
header) so the magic-byte gate accepts them; resize / EXIF /
normalization paths are still exercised because the upload endpoint
runs Pillow on every input regardless of size.
"""

from __future__ import annotations

import io
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from daymark_api.models.item_result import ItemResult
from daymark_api.models.scan import Scan
from daymark_api.models.user import User


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_jpeg_bytes(width: int = 100, height: int = 100, color: str = "white") -> bytes:
    """Return a freshly-encoded JPEG of the given dimensions."""

    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_png_bytes(width: int = 100, height: int = 100, color: str = "white") -> bytes:
    """Return a freshly-encoded PNG."""

    buf = io.BytesIO()
    img = Image.new("RGB", (width, height), color=color)
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def scan_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Any:
    """Redirect SCAN_ROOT to a per-test tmp_path.

    Both the router's :data:`SCAN_ROOT` and the scan_processor's
    :data:`SCAN_ROOT` point at ``/app/data/scans`` by default.  Tests
    that exercise the upload endpoint write JPEG files to disk; we
    redirect to ``tmp_path`` so the shared bind-mount stays clean.
    """

    root = tmp_path / "scans"
    root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("daymark_api.routers.scans.SCAN_ROOT", root)
    monkeypatch.setattr("daymark_api.scan_processor.SCAN_ROOT", root)
    return root


@pytest.fixture
def stub_process_scan(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace ``scan_engine.process_scan`` with a synthetic stub.

    The stub returns whatever ``calls['result']`` is set to. Tests that
    drive the BackgroundTask directly via ``await process_scan_task(...)``
    assign a ScanResult to ``calls['result']`` before invoking.

    Implementation detail: we patch the symbol IMPORTED into
    :mod:`daymark_api.scan_processor`, not the original in
    :mod:`daymark_scan_engine.orchestrator`. The processor does
    ``from daymark_scan_engine import process_scan`` at module load,
    so the local binding is what runtime calls hit.

    Path C note: ``process_scan`` is now only used as a QR-decode
    pre-pass — it never runs classification. Tests that exercise the
    classification step also need to configure :func:`stub_classify_via_vlm`.
    """

    calls: dict[str, Any] = {"result": None, "args": []}

    def _stub(*args: Any, **kwargs: Any) -> Any:
        calls["args"].append({"args": args, "kwargs": kwargs})
        return calls["result"]

    monkeypatch.setattr("daymark_api.scan_processor.process_scan", _stub)
    return calls


@pytest.fixture
def stub_classify_via_vlm(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Replace ``classify_via_vlm`` with a synthetic stub (Path C).

    Tests that drive ``process_scan_task`` past the QR step into
    classification assign a :class:`ClassifierResult` (or an exception
    instance) to ``calls['result']`` / ``calls['raises']`` before
    invoking the task.

    Same import-binding trick as :func:`stub_process_scan` — patch the
    symbol the scan processor's module bound at import time, not the
    original in :mod:`daymark_scan_engine.vlm`.
    """

    calls: dict[str, Any] = {"result": None, "raises": None, "args": []}

    def _stub(*args: Any, **kwargs: Any) -> Any:
        calls["args"].append({"args": args, "kwargs": kwargs})
        if calls["raises"] is not None:
            raise calls["raises"]
        return calls["result"]

    monkeypatch.setattr("daymark_api.scan_processor.classify_via_vlm", _stub)
    return calls


def _make_classifier_result(
    raw_cv: dict[str, dict[str, Any]] | None = None,
) -> Any:
    """Build a :class:`ClassifierResult` for the VLM stub to return."""

    from daymark_scan_engine import ClassifierResult

    return ClassifierResult(raw_cv=raw_cv or {}, errors=[])


def _make_scan_result(
    *,
    decoded_pid: str | None,
    raw_cv: dict[str, dict[str, Any]] | None = None,
    errors: list[str] | None = None,
    decoded_cd: int | None = 1,
    aligned_image_bytes: bytes | None = b"\xff\xd8\xff stub",
) -> Any:
    """Build a real :class:`ScanResult` for the stub to return."""

    from daymark_scan_engine import ScanResult

    return ScanResult(
        decoded_pid=decoded_pid,
        decoded_cd=decoded_cd,
        aligned_image_bytes=aligned_image_bytes if decoded_pid else None,
        raw_cv=raw_cv or {},
        errors=errors or [],
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _create_template(client: AsyncClient) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/templates",
        json={"name": "tpl", "title": "TPL"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_template_item(
    client: AsyncClient,
    template_id: str,
    *,
    label: str = "Item",
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/templates/{template_id}/items",
        json={"label": label},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_challenge(client: AsyncClient) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/challenges",
        json={
            "name": "ch",
            "total_days": 30,
            "start_date": "2026-01-01",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_page(
    client: AsyncClient,
    challenge_id: str,
    template_id: str,
) -> dict[str, Any]:
    response = await client.post(
        f"/api/v1/challenges/{challenge_id}/pages",
        json={
            "template_id": template_id,
            "challenge_day": 1,
            "iso_date": "2026-01-01",
            "display_date": "Lunes 01 de Enero",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _seed_template_item_roi(
    db_session: AsyncSession,
    template_item_id: UUID,
) -> None:
    """Seed a non-empty roi_config so the processor accepts the item."""

    from daymark_api.models.template_item import TemplateItem

    item = await db_session.get(TemplateItem, template_item_id)
    assert item is not None
    item.roi_config = {"x": 0.1, "y": 0.1, "w": 0.05, "h": 0.05}
    await db_session.flush()


# ---------------------------------------------------------------------------
# POST /api/v1/scans — happy / 413 / 415 / disk
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_scans_happy_path_returns_202(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """Valid JPEG → 202 with scan_id + processing_status='pending'."""

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}

    response = await client.post("/api/v1/scans", files=files)

    assert response.status_code == 202, response.text
    body = response.json()
    assert "scan_id" in body
    assert body["processing_status"] == "pending"
    UUID(body["scan_id"])


@pytest.mark.asyncio
async def test_post_scans_creates_disk_file(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """The upload lands at SCAN_ROOT/<scan_id>.jpg with valid JPEG bytes."""

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    response = await client.post("/api/v1/scans", files=files)
    assert response.status_code == 202

    scan_id = response.json()["scan_id"]
    expected = scan_root / f"{scan_id}.jpg"
    assert expected.exists(), f"Expected {expected} on disk after upload"
    # Pillow can re-open it.
    Image.open(expected).verify()


@pytest.mark.asyncio
async def test_post_scans_resizes_oversized_image(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """5000x3000 JPEG → on-disk JPEG longest edge ≤ 2000px."""

    big = _make_jpeg_bytes(width=5000, height=3000)
    files = {"image": ("big.jpg", big, "image/jpeg")}
    response = await client.post("/api/v1/scans", files=files)
    assert response.status_code == 202

    scan_id = response.json()["scan_id"]
    on_disk = Image.open(scan_root / f"{scan_id}.jpg")
    assert max(on_disk.size) <= 2000, f"Resized image {on_disk.size} exceeds 2000px"


@pytest.mark.asyncio
async def test_post_scans_oversize_returns_413(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """16MB payload → 413 with payload_too_large detail."""

    # 16MB of zeroes — magic bytes don't matter because size check
    # happens first. Pad with JPEG header to be safe.
    payload = b"\xff\xd8\xff\xe0" + b"\x00" * (16 * 1024 * 1024)
    files = {"image": ("huge.jpg", payload, "image/jpeg")}
    response = await client.post("/api/v1/scans", files=files)

    assert response.status_code == 413
    assert response.json() == {"detail": "payload_too_large"}


@pytest.mark.asyncio
async def test_post_scans_wrong_magic_bytes_returns_415(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """text/plain payload → 415 with unsupported_media_type detail."""

    files = {"image": ("not_an_image.txt", b"hello world", "text/plain")}
    response = await client.post("/api/v1/scans", files=files)

    assert response.status_code == 415
    assert response.json() == {"detail": "unsupported_media_type"}


@pytest.mark.asyncio
async def test_post_scans_png_normalized_to_jpeg(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """PNG upload → file on disk is JPEG (normalized)."""

    files = {"image": ("photo.png", _make_png_bytes(), "image/png")}
    response = await client.post("/api/v1/scans", files=files)
    assert response.status_code == 202

    scan_id = response.json()["scan_id"]
    on_disk = Image.open(scan_root / f"{scan_id}.jpg")
    assert on_disk.format == "JPEG"


@pytest.mark.asyncio
async def test_post_scans_inserts_pending_row(
    client: AsyncClient,
    scan_root: Any,
    db_session: AsyncSession,
) -> None:
    """Every successful upload inserts a pending row scoped to the user."""

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    response = await client.post("/api/v1/scans", files=files)
    assert response.status_code == 202
    scan_id = UUID(response.json()["scan_id"])

    scan = await db_session.get(Scan, scan_id)
    assert scan is not None
    assert scan.processing_status == "pending"
    assert scan.uploaded_by_user_id is not None
    assert scan.page_instance_id is None
    assert scan.image_path.endswith(f"{scan_id}.jpg")


# ---------------------------------------------------------------------------
# GET /api/v1/scans/{id} — happy / cross-user / unknown
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_scan_pending_returns_200(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """GET on a pre-resolution row by the uploader returns 200."""

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = upload.json()["scan_id"]

    response = await client.get(f"/api/v1/scans/{scan_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scan_id"] == scan_id
    assert body["processing_status"] == "pending"
    assert body["raw_cv"] is None
    assert body["error"] is None
    assert body["page_instance_id"] is None


@pytest.mark.asyncio
async def test_get_scan_unknown_returns_404(
    client: AsyncClient,
) -> None:
    """A random UUID returns 404 with not_found detail."""

    response = await client.get(f"/api/v1/scans/{uuid4()}")
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


@pytest.mark.asyncio
async def test_get_scan_cross_user_returns_404(
    client: AsyncClient,
    scan_root: Any,
    db_session: AsyncSession,
    other_user: User,
) -> None:
    """A scan owned by another user is invisible (404)."""

    # Insert a foreign scan directly via the ORM — the upload endpoint
    # always uses the seeded user, so we manually attach a row to
    # other_user to probe the cross-user gate.
    foreign_scan = Scan(
        page_instance_id=None,
        uploaded_by_user_id=other_user.id,
        image_path="/app/data/scans/foreign.jpg",
        processing_status="pending",
    )
    db_session.add(foreign_scan)
    await db_session.flush()

    response = await client.get(f"/api/v1/scans/{foreign_scan.id}")
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


@pytest.mark.asyncio
async def test_get_scan_after_processing_returns_raw_cv(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Once the BackgroundTask runs, raw_cv is populated.

    Path C: ``process_scan`` returns the QR decode only; ``raw_cv`` is
    sourced from :func:`classify_via_vlm`.
    """

    from daymark_api.scan_processor import process_scan_task

    # Arrange: template + page + active checkbox item
    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item["id"]))
    await db_session.commit()

    # Upload
    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    # First-pass QR result is what the processor consults for page
    # resolution; ``raw_cv`` on it is irrelevant under Path C.
    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])

    # The VLM is what populates ``raw_cv`` now.
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item["id"]: {"value": "filled", "confidence": 0.95, "source": "vlm"}
        },
    )

    # Drive the BackgroundTask directly.
    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["processing_status"] == "completed"
    assert body["raw_cv"] is not None
    assert item["id"] in body["raw_cv"]
    assert body["raw_cv"][item["id"]]["value"] == "filled"
    assert body["raw_cv"][item["id"]]["source"] == "vlm"
    assert body["page_instance_id"] == page["id"]


# ---------------------------------------------------------------------------
# PATCH /api/v1/scans/{id}/confirm — happy / cross-user / overrides
# ---------------------------------------------------------------------------


async def _upload_and_complete_scan(
    client: AsyncClient,
    db_session: AsyncSession,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    *,
    cv_value: str = "filled",
    cv_confidence: float = 0.9,
) -> tuple[UUID, dict[str, Any], dict[str, Any]]:
    """Helper: upload + drive task → return (scan_id, page, item).

    Path C: the QR-decode pre-pass (``process_scan``) is stubbed with a
    minimal positive result, and the actual classification comes from
    the VLM stub (``classify_via_vlm``).
    """

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item["id"]: {
                "value": cv_value,
                "confidence": cv_confidence,
                "source": "vlm",
            }
        },
    )
    await process_scan_task(scan_id, session=db_session)
    return scan_id, page, item


@pytest.mark.asyncio
async def test_patch_confirm_happy_writes_item_results(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """PATCH with values matching CV → item_results inserted with corrected_manually=False."""

    scan_id, page, item = await _upload_and_complete_scan(
        client, db_session, stub_process_scan, stub_classify_via_vlm, cv_value="filled"
    )

    response = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={
            "values": [
                {"template_item_id": item["id"], "value_bool": True},
            ],
            "delete_image_on_confirm": False,
        },
    )

    assert response.status_code == 200, response.text
    # Row exists in item_results.
    stmt = select(ItemResult).where(
        ItemResult.page_instance_id == UUID(page["id"]),
        ItemResult.template_item_id == UUID(item["id"]),
    )
    saved = (await db_session.execute(stmt)).scalar_one()
    assert saved.value_bool is True
    assert saved.source == "cv"
    assert saved.corrected_manually is False
    assert saved.scan_id == scan_id


@pytest.mark.asyncio
async def test_patch_confirm_user_override_sets_corrected_manually(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """User submits opposite of CV → corrected_manually=True."""

    scan_id, page, item = await _upload_and_complete_scan(
        client, db_session, stub_process_scan, stub_classify_via_vlm, cv_value="empty"
    )

    response = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={
            "values": [
                {"template_item_id": item["id"], "value_bool": True},
            ],
        },
    )
    assert response.status_code == 200, response.text

    stmt = select(ItemResult).where(
        ItemResult.page_instance_id == UUID(page["id"]),
        ItemResult.template_item_id == UUID(item["id"]),
    )
    saved = (await db_session.execute(stmt)).scalar_one()
    assert saved.value_bool is True
    assert saved.corrected_manually is True


@pytest.mark.asyncio
async def test_patch_confirm_idempotent_overwrites(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Re-confirming with different values UPDATES instead of duplicating."""

    scan_id, page, item = await _upload_and_complete_scan(
        client, db_session, stub_process_scan, stub_classify_via_vlm, cv_value="filled"
    )

    # First confirm: True
    first = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={"values": [{"template_item_id": item["id"], "value_bool": True}]},
    )
    assert first.status_code == 200

    # Second confirm: False
    second = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={"values": [{"template_item_id": item["id"], "value_bool": False}]},
    )
    assert second.status_code == 200

    # Exactly one row, value=False.
    stmt = select(ItemResult).where(
        ItemResult.page_instance_id == UUID(page["id"]),
        ItemResult.template_item_id == UUID(item["id"]),
    )
    rows = (await db_session.execute(stmt)).scalars().all()
    assert len(rows) == 1
    assert rows[0].value_bool is False


@pytest.mark.asyncio
async def test_patch_confirm_delete_image_unlinks(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """delete_image_on_confirm=true unlinks the file at SCAN_ROOT/<id>.jpg."""

    scan_id, _page, item = await _upload_and_complete_scan(
        client, db_session, stub_process_scan, stub_classify_via_vlm, cv_value="filled"
    )
    expected_file = scan_root / f"{scan_id}.jpg"
    assert expected_file.exists()

    response = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={
            "values": [{"template_item_id": item["id"], "value_bool": True}],
            "delete_image_on_confirm": True,
        },
    )
    assert response.status_code == 200
    assert not expected_file.exists()


@pytest.mark.asyncio
async def test_patch_confirm_cross_user_returns_404(
    client: AsyncClient,
    scan_root: Any,
    db_session: AsyncSession,
    other_user: User,
) -> None:
    """PATCH on a foreign scan → 404."""

    foreign_scan = Scan(
        page_instance_id=None,
        uploaded_by_user_id=other_user.id,
        image_path="/app/data/scans/foreign.jpg",
        processing_status="pending",
    )
    db_session.add(foreign_scan)
    await db_session.flush()

    response = await client.patch(
        f"/api/v1/scans/{foreign_scan.id}/confirm",
        json={"values": []},
    )
    assert response.status_code == 404
    assert response.json() == {"detail": "not_found"}


@pytest.mark.asyncio
async def test_patch_confirm_pending_returns_422(
    client: AsyncClient,
    scan_root: Any,
) -> None:
    """PATCH on a pending scan → 422 scan_not_reviewable."""

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = upload.json()["scan_id"]

    response = await client.patch(
        f"/api/v1/scans/{scan_id}/confirm",
        json={"values": []},
    )
    assert response.status_code == 422
    assert response.json() == {"detail": "scan_not_reviewable"}


# ---------------------------------------------------------------------------
# process_scan_task — failure modes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_process_scan_task_qr_not_detected(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """scan_engine returns errors=['qr_not_detected'] → status='failed', error='qr_not_detected'."""

    from daymark_api.scan_processor import process_scan_task

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(
        decoded_pid=None,
        errors=["qr_not_detected"],
    )

    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["processing_status"] == "failed"
    assert body["error"] == "qr_not_detected"
    assert body["page_instance_id"] is None


@pytest.mark.asyncio
async def test_process_scan_task_qr_unknown_page(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """QR decodes to a pid no one owns → status='failed', error='qr_unknown_page'."""

    from daymark_api.scan_processor import process_scan_task

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    # decoded_pid points at a random UUID not in any user's pages
    stub_process_scan["result"] = _make_scan_result(
        decoded_pid=str(uuid4()),
    )

    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["processing_status"] == "failed"
    assert body["error"] == "qr_unknown_page"


@pytest.mark.asyncio
async def test_process_scan_task_all_ambiguous_needs_review(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Every classification = ambiguous → status='needs_review' (not failed).

    Path C note: the VLM does not currently emit ``ambiguous`` — the
    branch is preserved in the orchestrator for forward-compatibility
    (e.g. confidence-floor gating). We synthesize that condition via
    the stub here to keep the persistence code path covered.
    """

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item["id"]: {
                "value": "ambiguous",
                "confidence": 0.5,
                "source": "vlm",
            }
        },
    )
    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["processing_status"] == "needs_review"
    assert body["error"] is None
    assert body["raw_cv"] is not None


# ---------------------------------------------------------------------------
# VLM classifier tests (Path C)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vlm_failure_marks_scan_unavailable(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """``classify_via_vlm`` raises → scan flagged failed with error='vlm_unavailable'."""

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["raises"] = RuntimeError("simulated VLM outage")

    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["processing_status"] == "failed"
    assert body["error"] == "vlm_unavailable"
    # page_instance_id is intentionally cleared on the failure path so
    # the row matches the spec invariant for failed scans.
    assert body["page_instance_id"] is None


@pytest.mark.asyncio
async def test_vlm_confidence_passes_through(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """VLM 0.92 confidence reaches raw_cv unchanged — no re-quantization."""

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item = await _create_template_item(client, tpl["id"])
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item["id"]: {"value": "filled", "confidence": 0.92, "source": "vlm"}
        }
    )

    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["raw_cv"][item["id"]]["confidence"] == pytest.approx(0.92)


@pytest.mark.asyncio
async def test_vlm_source_is_vlm_on_every_item(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """Every persisted item carries ``source: 'vlm'`` after Path C."""

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item_a = await _create_template_item(client, tpl["id"], label="Agua 2L")
    item_b = await _create_template_item(client, tpl["id"], label="Yoga 30min")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item_a["id"]))
    await _seed_template_item_roi(db_session, UUID(item_b["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item_a["id"]: {"value": "filled", "confidence": 0.95, "source": "vlm"},
            item_b["id"]: {"value": "empty", "confidence": 0.88, "source": "vlm"},
        }
    )

    await process_scan_task(scan_id, session=db_session)

    response = await client.get(f"/api/v1/scans/{scan_id}")
    body = response.json()
    assert body["processing_status"] == "completed"
    assert body["raw_cv"][item_a["id"]]["source"] == "vlm"
    assert body["raw_cv"][item_b["id"]]["source"] == "vlm"


@pytest.mark.asyncio
async def test_vlm_called_with_ordered_items(
    client: AsyncClient,
    scan_root: Any,
    stub_process_scan: dict[str, Any],
    stub_classify_via_vlm: dict[str, Any],
    db_session: AsyncSession,
) -> None:
    """The orchestrator passes items to the VLM in template position_index order.

    This proves the integration boundary contract — the VLM tool result's
    ``index`` is interpreted against this same ordered list.
    """

    from daymark_api.scan_processor import process_scan_task

    tpl = await _create_template(client)
    item_first = await _create_template_item(client, tpl["id"], label="First")
    item_second = await _create_template_item(client, tpl["id"], label="Second")
    ch = await _create_challenge(client)
    page = await _create_page(client, ch["id"], tpl["id"])
    await _seed_template_item_roi(db_session, UUID(item_first["id"]))
    await _seed_template_item_roi(db_session, UUID(item_second["id"]))
    await db_session.commit()

    files = {"image": ("photo.jpg", _make_jpeg_bytes(), "image/jpeg")}
    upload = await client.post("/api/v1/scans", files=files)
    scan_id = UUID(upload.json()["scan_id"])

    stub_process_scan["result"] = _make_scan_result(decoded_pid=page["id"])
    stub_classify_via_vlm["result"] = _make_classifier_result(
        raw_cv={
            item_first["id"]: {"value": "filled", "confidence": 1.0, "source": "vlm"},
        }
    )

    await process_scan_task(scan_id, session=db_session)

    # Verify what the VLM was called with — args[0] is the second
    # invocation (first is the QR pre-pass via process_scan; the VLM is
    # the only one in stub_classify_via_vlm).
    assert len(stub_classify_via_vlm["args"]) == 1
    call = stub_classify_via_vlm["args"][0]
    items_arg = call["args"][1]  # (image_bytes, items)
    assert [i.id for i in items_arg] == [item_first["id"], item_second["id"]]
    assert [i.label for i in items_arg] == ["First", "Second"]


# ---------------------------------------------------------------------------
# Pure VLM module tests (no DB / no API)
# ---------------------------------------------------------------------------


def test_classify_via_vlm_empty_items_short_circuits() -> None:
    """An empty items list returns an empty raw_cv without calling the SDK."""

    from daymark_scan_engine import classify_via_vlm

    # No client passed; if the function tried to build one it'd crash
    # on the missing API key. Empty items must not even attempt that.
    result = classify_via_vlm(b"\xff\xd8\xff stub", [], client=None)
    assert result.raw_cv == {}
    assert result.errors == []


def test_classify_via_vlm_happy_with_fake_client() -> None:
    """End-to-end happy path with a fake SDK client returning a tool_use block."""

    from types import SimpleNamespace

    from daymark_scan_engine import (
        ItemForClassification,
        classify_via_vlm,
    )

    items = [
        ItemForClassification(id="item-a", label="Agua 2L"),
        ItemForClassification(id="item-b", label="Yoga"),
    ]

    captured: dict[str, Any] = {}

    class _FakeMessages:
        def create(self, **kwargs: Any) -> Any:
            captured.update(kwargs)
            return SimpleNamespace(
                content=[
                    SimpleNamespace(
                        type="tool_use",
                        name="report_checkboxes",
                        input={
                            "items": [
                                {"index": 0, "marked": True, "confidence": 0.93},
                                {"index": 1, "marked": False, "confidence": 0.81},
                            ],
                        },
                    ),
                ],
            )

    class _FakeClient:
        def __init__(self) -> None:
            self.messages = _FakeMessages()

    result = classify_via_vlm(b"\xff\xd8\xff stub", items, client=_FakeClient())
    assert set(result.raw_cv.keys()) == {"item-a", "item-b"}
    assert result.raw_cv["item-a"] == {
        "value": "filled",
        "confidence": pytest.approx(0.93),
        "source": "vlm",
    }
    assert result.raw_cv["item-b"] == {
        "value": "empty",
        "confidence": pytest.approx(0.81),
        "source": "vlm",
    }
    # Sanity: model_id pinned, tool_choice forced, system prompt cached.
    assert captured["model"] == "claude-haiku-4-5-20251001"
    assert captured["tool_choice"] == {
        "type": "tool",
        "name": "report_checkboxes",
    }
    system_blocks = captured["system"]
    assert isinstance(system_blocks, list) and len(system_blocks) == 1
    assert system_blocks[0]["cache_control"] == {"type": "ephemeral"}


def test_classify_via_vlm_ignores_out_of_range_indices() -> None:
    """Hallucinated index out of range is skipped, not crashed on."""

    from types import SimpleNamespace

    from daymark_scan_engine import (
        ItemForClassification,
        classify_via_vlm,
    )

    items = [ItemForClassification(id="only", label="Only one")]

    class _FakeClient:
        class messages:  # type: ignore[no-redef]
            @staticmethod
            def create(**kwargs: Any) -> Any:
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(
                            type="tool_use",
                            name="report_checkboxes",
                            input={
                                "items": [
                                    {"index": 0, "marked": True, "confidence": 0.9},
                                    # Bogus index — must be ignored.
                                    {"index": 99, "marked": True, "confidence": 1.0},
                                ],
                            },
                        ),
                    ],
                )

    result = classify_via_vlm(b"\xff\xd8\xff stub", items, client=_FakeClient())
    assert list(result.raw_cv.keys()) == ["only"]


def test_classify_via_vlm_missing_tool_use_returns_error() -> None:
    """Defensive: a response without the forced tool block surfaces vlm_no_tool_call."""

    from types import SimpleNamespace

    from daymark_scan_engine import (
        ItemForClassification,
        classify_via_vlm,
    )

    items = [ItemForClassification(id="x", label="X")]

    class _FakeClient:
        class messages:  # type: ignore[no-redef]
            @staticmethod
            def create(**kwargs: Any) -> Any:
                return SimpleNamespace(
                    content=[
                        SimpleNamespace(type="text", text="oops"),
                    ],
                )

    result = classify_via_vlm(b"\xff\xd8\xff stub", items, client=_FakeClient())
    assert result.raw_cv == {}
    assert result.errors == ["vlm_no_tool_call"]


@pytest.mark.asyncio
async def test_openapi_smoke_includes_scans_routes(client: AsyncClient) -> None:
    """OpenAPI document lists the three scans endpoints."""

    response = await client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]

    assert "/api/v1/scans" in paths
    assert "post" in paths["/api/v1/scans"]
    assert "/api/v1/scans/{scan_id}" in paths
    assert "get" in paths["/api/v1/scans/{scan_id}"]
    assert "/api/v1/scans/{scan_id}/confirm" in paths
    assert "patch" in paths["/api/v1/scans/{scan_id}/confirm"]
