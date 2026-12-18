"""On-disk library: uploaded documents and generated PDF reports, so both survive restarts.

Layout under the data directory (FINAI_DATA_DIR, default backend/data, git-ignored):
    uploads/<document_id><ext>   original files        uploads/index.json   their metadata
    reports/<report_id>.pdf      generated reports     reports/index.json   their metadata
"""
from __future__ import annotations

import io
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pypdf import PdfReader

MIN_READABLE_CHARS = 200   # below this a file is treated as having no usable text
MAX_REPORTS = 100          # oldest generated reports are deleted beyond this


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def extract_pages(filename: str, data: bytes) -> Tuple[List[Tuple[Optional[int], str]], Dict[str, Any]]:
    """[(page or None, text)] plus readability stats. PDFs keep page numbers; text files have none."""
    if filename.lower().endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        pages = [(i, (p.extract_text() or "").strip()) for i, p in enumerate(reader.pages, 1)]
        with_text = sum(1 for _, t in pages if len(t) >= 40)
        stats = {"pages": len(pages), "pages_with_text": with_text}
    else:
        pages = [(None, data.decode("utf-8", errors="ignore"))]
        stats = {"pages": None, "pages_with_text": None}
    stats["characters"] = sum(len(t) for _, t in pages)
    warnings = []
    if stats["pages"] and stats["pages_with_text"] < stats["pages"] * 0.5 and stats["characters"] >= MIN_READABLE_CHARS:
        warnings.append(f"Only {stats['pages_with_text']} of {stats['pages']} pages have readable text; the rest look like scanned images and cannot be searched.")
    stats["warnings"] = warnings
    stats["readable"] = stats["characters"] >= MIN_READABLE_CHARS
    return pages, stats


class Library:
    def __init__(self, root: os.PathLike | str):
        self.root = Path(root)
        self.uploads_dir = self.root / "uploads"
        self.reports_dir = self.root / "reports"
        self._lock = threading.Lock()

    # ------------------------------------------------------------ helpers
    def _read(self, path: Path) -> List[Dict[str, Any]]:
        try:
            return json.loads(path.read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            return []

    def _write(self, path: Path, rows: List[Dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, indent=1), "utf-8")
        tmp.replace(path)  # atomic: a crash never leaves a half-written index

    # ------------------------------------------------------------ uploads
    def uploads(self) -> List[Dict[str, Any]]:
        return self._read(self.uploads_dir / "index.json")

    def upload_path(self, meta: Dict[str, Any]) -> Path:
        return self.uploads_dir / meta["stored_as"]

    def add_upload(self, filename: str, data: bytes, symbol: Optional[str], stats: Dict[str, Any]) -> Dict[str, Any]:
        doc_id = str(uuid.uuid4())
        ext = Path(filename).suffix.lower()[:8] or ".txt"
        meta = {"document_id": doc_id, "filename": filename, "stored_as": doc_id + ext, "symbol": symbol,
                "uploaded_at": now(), "size_bytes": len(data), **{k: stats[k] for k in ("pages", "pages_with_text", "characters", "warnings")}}
        with self._lock:
            self.uploads_dir.mkdir(parents=True, exist_ok=True)
            (self.uploads_dir / meta["stored_as"]).write_bytes(data)
            self._write(self.uploads_dir / "index.json", self.uploads() + [meta])
        return meta

    def update_upload(self, doc_id: str, **changes) -> Optional[Dict[str, Any]]:
        with self._lock:
            rows = self.uploads()
            for r in rows:
                if r["document_id"] == doc_id:
                    r.update(changes)
                    self._write(self.uploads_dir / "index.json", rows)
                    return r
        return None

    def remove_upload(self, doc_id: str) -> bool:
        with self._lock:
            rows = self.uploads()
            keep = [r for r in rows if r["document_id"] != doc_id]
            if len(keep) == len(rows):
                return False
            for r in rows:
                if r["document_id"] == doc_id:
                    (self.uploads_dir / r["stored_as"]).unlink(missing_ok=True)
            self._write(self.uploads_dir / "index.json", keep)
            return True

    # ------------------------------------------------------------ reports
    def reports(self) -> List[Dict[str, Any]]:
        return sorted(self._read(self.reports_dir / "index.json"), key=lambda r: r["created_at"], reverse=True)

    def report_path(self, report_id: str) -> Optional[Path]:
        if not any(r["report_id"] == report_id for r in self.reports()):
            return None  # only ids from the index, never a path built from user input
        return self.reports_dir / f"{report_id}.pdf"

    def add_report(self, pdf: bytes, *, kind: str, title: str, filename: str, symbols: List[str]) -> Dict[str, Any]:
        meta = {"report_id": str(uuid.uuid4()), "kind": kind, "title": title, "filename": filename, "symbols": symbols,
                "created_at": now(), "size_bytes": len(pdf)}
        with self._lock:
            self.reports_dir.mkdir(parents=True, exist_ok=True)
            (self.reports_dir / f"{meta['report_id']}.pdf").write_bytes(pdf)
            rows = sorted(self._read(self.reports_dir / "index.json") + [meta], key=lambda r: r["created_at"], reverse=True)
            for old in rows[MAX_REPORTS:]:
                (self.reports_dir / f"{old['report_id']}.pdf").unlink(missing_ok=True)
            self._write(self.reports_dir / "index.json", rows[:MAX_REPORTS])
        return meta

    def remove_report(self, report_id: str) -> bool:
        with self._lock:
            rows = self._read(self.reports_dir / "index.json")
            keep = [r for r in rows if r["report_id"] != report_id]
            if len(keep) == len(rows):
                return False
            (self.reports_dir / f"{report_id}.pdf").unlink(missing_ok=True)
            self._write(self.reports_dir / "index.json", keep)
            return True
