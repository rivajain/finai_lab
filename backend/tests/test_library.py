import io

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

import app.main as main
from app.library import Library, extract_pages

TEXT = ("Revenue grew because demand for cloud subscriptions rose sharply across every region. " * 6).strip()


def pdf_bytes(pages):
    """A PDF whose pages carry the given text; an empty string makes an image-only (blank) page."""
    buf = io.BytesIO(); c = canvas.Canvas(buf)
    for text in pages:
        y = 800
        for i in range(0, len(text), 90):
            c.drawString(40, y, text[i:i + 90]); y -= 14
        c.showPage()
    c.save(); return buf.getvalue()


@pytest.fixture
def client():
    yield TestClient(main.app)
    for d in [d for d in main.DOC_META.values() if d.get("source") == "Upload"]:
        main.remove_documents([d["document_id"]])


def upload(client, name, data, symbol=None):
    form = {"symbol": symbol} if symbol is not None else {}
    return client.post("/api/documents/upload", files={"file": (name, data)}, data=form)


def test_extract_pages_flags_scanned_pages():
    pages, stats = extract_pages("a.pdf", pdf_bytes([TEXT, "", "", ""]))
    assert stats["pages"] == 4 and stats["pages_with_text"] == 1 and stats["readable"]
    assert "scanned" in stats["warnings"][0]
    assert pages[0][0] == 1


def test_image_only_pdf_is_rejected_with_advice(client, isolated_library):
    r = upload(client, "scan.pdf", pdf_bytes(["", ""]))
    assert r.status_code == 422 and "no readable text" in r.json()["detail"] and "OCR" in r.json()["detail"]
    assert isolated_library.uploads() == []


def test_bad_type_and_empty_file_are_rejected(client):
    assert upload(client, "x.docx", b"abc").status_code == 422
    assert upload(client, "x.txt", b"").status_code == 422


def test_upload_is_saved_scoped_and_survives_a_restart(client, isolated_library):
    r = upload(client, "notes.txt", TEXT.encode(), symbol=" msft ")
    assert r.status_code == 200
    doc = r.json(); doc_id = doc["document_id"]
    assert doc["symbol"] == "MSFT" and doc["source"] == "Upload" and doc["chunks"] >= 1
    assert isolated_library.upload_path(isolated_library.uploads()[0]).read_bytes() == TEXT.encode()

    # scoped: searched for MSFT, not for AAPL
    assert any(s["document_id"] == doc_id for s in main.retrieve_documents("cloud subscriptions demand", symbol="MSFT"))
    assert not any(s["document_id"] == doc_id for s in main.retrieve_documents("cloud subscriptions demand", symbol="AAPL"))

    # "restart": the in-memory index is lost, then rebuilt from disk with the same id and scope
    main.remove_documents([doc_id]); assert doc_id not in main.DOC_META
    assert main.restore_uploads() == 1
    assert main.DOC_META[doc_id]["symbol"] == "MSFT" and main.DOC_META[doc_id]["filename"] == "notes.txt"


def test_change_scope_then_delete(client, isolated_library):
    doc_id = upload(client, "notes.txt", TEXT.encode(), symbol="MSFT").json()["document_id"]
    r = client.patch(f"/api/documents/{doc_id}", json={"symbol": ""})
    assert r.status_code == 200 and r.json()["symbol"] is None
    assert any(s["document_id"] == doc_id for s in main.retrieve_documents("cloud subscriptions", symbol="AAPL"))
    assert isolated_library.uploads()[0]["symbol"] is None

    assert client.delete(f"/api/documents/{doc_id}").status_code == 200
    assert doc_id not in main.DOC_META and isolated_library.uploads() == []
    assert not any(p.suffix == ".txt" for p in isolated_library.uploads_dir.iterdir())
    assert client.delete(f"/api/documents/{doc_id}").status_code == 404


def test_sec_filings_cannot_be_deleted_through_the_upload_api(client):
    meta = main.index_document("X 10-K", [(None, TEXT)], symbol="XYZ", source="SEC EDGAR")
    try:
        assert client.delete(f"/api/documents/{meta['document_id']}").status_code == 404
        assert client.patch(f"/api/documents/{meta['document_id']}", json={"symbol": "AAA"}).status_code == 404
    finally:
        main.remove_documents([meta["document_id"]])


def test_uploads_in_scope_counts_global_and_matching_uploads(client):
    upload(client, "all.txt", TEXT.encode())
    upload(client, "msft.txt", TEXT.encode(), symbol="MSFT")
    assert main.uploads_in_scope("MSFT") == 2 and main.uploads_in_scope("AAPL") == 1


def test_reports_are_listed_downloaded_and_deleted(client, isolated_library):
    meta = isolated_library.add_report(b"%PDF-1.4 test", kind="esg", title="AAA · ESG assessment", filename="FinAI_AAA_ESG.pdf", symbols=["AAA"])
    listed = client.get("/api/reports").json()["reports"]
    assert [r["report_id"] for r in listed] == [meta["report_id"]]
    r = client.get(f"/api/reports/{meta['report_id']}")
    assert r.status_code == 200 and r.content == b"%PDF-1.4 test" and "FinAI_AAA_ESG.pdf" in r.headers["content-disposition"]
    assert client.get("/api/reports/../uploads/index.json").status_code == 404
    assert client.get("/api/reports/not-an-id").status_code == 404
    assert client.delete(f"/api/reports/{meta['report_id']}").status_code == 200
    assert client.get("/api/reports").json()["reports"] == []


def test_old_reports_are_pruned(tmp_path, monkeypatch):
    import app.library as lib_mod
    monkeypatch.setattr(lib_mod, "MAX_REPORTS", 3)
    lib = Library(tmp_path)
    ids = [lib.add_report(b"%PDF", kind="equity", title=str(i), filename="f.pdf", symbols=[]) ["report_id"] for i in range(5)]
    kept = {r["report_id"] for r in lib.reports()}
    assert kept == set(ids[-3:]) and len(list(lib.reports_dir.glob("*.pdf"))) == 3
