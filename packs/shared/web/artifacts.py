"""Scoped read-only artifact preview and download helpers for the desktop chat viewer.

Only serves regular files strictly inside `<root>/.powerpacks/` with safe document/data
extensions (`.csv`, `.tsv`, `.xlsx`, `.md`, `.markdown`, `.json`, `.jsonl`, `.txt`,
`.yaml`, `.yml`, `.log`). Rejects path traversal, symlink escapes, credentials/auth
folders, and database files.
"""
from __future__ import annotations

import csv
import json
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ALLOWED_EXTENSIONS: dict[str, tuple[str, str]] = {
    ".csv": ("table", "text/csv; charset=utf-8"),
    ".tsv": ("table", "text/tab-separated-values; charset=utf-8"),
    ".xlsx": ("table", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ".md": ("markdown", "text/markdown; charset=utf-8"),
    ".markdown": ("markdown", "text/markdown; charset=utf-8"),
    ".json": ("json", "application/json; charset=utf-8"),
    ".jsonl": ("json", "application/x-ndjson; charset=utf-8"),
    ".txt": ("text", "text/plain; charset=utf-8"),
    ".log": ("text", "text/plain; charset=utf-8"),
    ".yaml": ("text", "text/yaml; charset=utf-8"),
    ".yml": ("text", "text/yaml; charset=utf-8"),
}

# Sensitive subdirectories or filename fragments inside .powerpacks that must never be served
BLOCKED_PATH_PARTS: frozenset[str] = frozenset({
    "codex-home",
    "auth",
    "tokens",
    "credentials",
    "cookies",
    "secrets",
})
BLOCKED_FILENAME_FRAGMENTS: tuple[str, ...] = (
    "credential",
    "secret",
    "token",
    "cookie",
    "auth",
    ".env",
    "apikey",
    "api_key",
    "api-key",
    "password",
)

MAX_PREVIEW_ROWS = 2000
MAX_PREVIEW_TEXT_BYTES = 512 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 100 * 1024 * 1024

_XLSX_NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


class ArtifactError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _clean_raw_path(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("file://"):
        parsed = urllib.parse.urlparse(text)
        text = urllib.parse.unquote(parsed.path)
    # Strip trailing line anchors like #L10-L20
    if "#" in text:
        text = text.split("#", 1)[0]
    return text.strip()


def resolve_artifact_path(root: Path, raw_path: str) -> tuple[Path, str]:
    """Validate and resolve a requested artifact path strictly inside `<root>/.powerpacks/`.

    Returns `(resolved_path, normalized_relative_path)`.
    """
    cleaned = _clean_raw_path(raw_path)
    if not cleaned or "\x00" in cleaned:
        raise ArtifactError("Missing or invalid artifact path", status=400)

    root_resolved = root.resolve()
    allowed_root = (root_resolved / ".powerpacks").resolve()

    cand = Path(cleaned)
    if not cand.is_absolute():
        cand = root_resolved / cleaned
    try:
        resolved = cand.resolve(strict=False)
    except OSError as exc:
        raise ArtifactError(f"Unreadable artifact path: {exc}", status=400) from exc

    try:
        rel_inside_pp = resolved.relative_to(allowed_root)
    except ValueError as exc:
        raise ArtifactError("Artifact path must be inside .powerpacks/", status=403) from exc

    parts_lower = {p.lower() for p in rel_inside_pp.parts}
    if parts_lower & BLOCKED_PATH_PARTS:
        raise ArtifactError("Access to protected directory denied", status=403)
    fname_lower = resolved.name.lower()
    if any(frag in fname_lower for frag in BLOCKED_FILENAME_FRAGMENTS):
        raise ArtifactError("Access to protected file denied", status=403)

    if not resolved.exists():
        raise ArtifactError("Artifact not found", status=404)
    if not resolved.is_file():
        raise ArtifactError("Artifact path is not a file", status=400)

    ext = resolved.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ArtifactError(f"Unsupported artifact file type: {ext or '(none)'}", status=415)

    rel_from_root = ".powerpacks/" + rel_inside_pp.as_posix()
    return resolved, rel_from_root


def _parse_delimited(path: Path, delimiter: str) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8", errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        try:
            first = next(reader)
        except StopIteration:
            return [{"name": path.stem, "head": [], "rows": [], "total_rows": 0, "truncated": False}]
        head = [str(c) for c in first]
        width = len(head)
        preview_rows: list[list[str]] = []
        total_rows = 0
        for row in reader:
            total_rows += 1
            if len(preview_rows) < MAX_PREVIEW_ROWS:
                padded = [str(c) for c in row[:width]]
                if len(padded) < width:
                    padded.extend([""] * (width - len(padded)))
                preview_rows.append(padded)
    return [
        {
            "name": path.stem,
            "head": head,
            "rows": preview_rows,
            "total_rows": total_rows,
            "truncated": total_rows > MAX_PREVIEW_ROWS,
        }
    ]


def _col_ref_to_idx(ref: str) -> int:
    letters = "".join(ch for ch in ref if ch.isalpha()).upper()
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return max(idx - 1, 0)


def _parse_xlsx(path: Path) -> list[dict[str, Any]]:
    """Zero-dependency OOXML .xlsx sheet parser supporting inlineStr, sharedStrings, and values."""
    sheets_out: list[dict[str, Any]] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise ArtifactError("Workbook is too large for inline preview; use Download instead.", status=413)
            names = set(zf.namelist())
            shared_strings: list[str] = []
            if "xl/sharedStrings.xml" in names:
                ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in ss_root.findall("s:si", _XLSX_NS):
                    parts = [t.text or "" for t in si.findall(".//s:t", _XLSX_NS)]
                    shared_strings.append("".join(parts))

            # Map workbook sheet names -> target xml paths
            rel_targets: dict[str, str] = {}
            if "xl/_rels/workbook.xml.rels" in names:
                rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
                for rel in rels_root:
                    rid = rel.attrib.get("Id", "")
                    target = rel.attrib.get("Target", "").lstrip("/")
                    if target and not target.startswith("xl/"):
                        target = "xl/" + target
                    if rid:
                        rel_targets[rid] = target

            sheet_entries: list[tuple[str, str]] = []
            if "xl/workbook.xml" in names:
                wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
                for sh in wb_root.findall(".//s:sheets/s:sheet", _XLSX_NS):
                    sname = sh.attrib.get("name", "Sheet")
                    rid = sh.attrib.get(
                        "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id",
                        "",
                    )
                    target = rel_targets.get(rid, "")
                    if target in names:
                        sheet_entries.append((sname, target))

            if not sheet_entries:
                for n in sorted(names):
                    if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"):
                        sheet_entries.append((Path(n).stem, n))

            for sname, target in sheet_entries:
                root_el = ET.fromstring(zf.read(target))
                parsed_rows: list[list[str]] = []
                max_cols = 0
                for row_el in root_el.findall(".//s:sheetData/s:row", _XLSX_NS):
                    cells: dict[int, str] = {}
                    fallback_col = 0
                    for c_el in row_el.findall("s:c", _XLSX_NS):
                        ref = c_el.attrib.get("r", "")
                        col_i = _col_ref_to_idx(ref) if ref else fallback_col
                        fallback_col = col_i + 1
                        ctype = c_el.attrib.get("t", "")
                        val = ""
                        if ctype == "inlineStr":
                            val = "".join(t.text or "" for t in c_el.findall(".//s:t", _XLSX_NS))
                        elif ctype == "s":
                            v_el = c_el.find("s:v", _XLSX_NS)
                            if v_el is not None and v_el.text and v_el.text.isdigit():
                                si_idx = int(v_el.text)
                                val = shared_strings[si_idx] if 0 <= si_idx < len(shared_strings) else ""
                        elif ctype == "str":
                            v_el = c_el.find("s:v", _XLSX_NS)
                            val = (v_el.text or "") if v_el is not None else ""
                        else:
                            v_el = c_el.find("s:v", _XLSX_NS)
                            val = (v_el.text or "") if v_el is not None else ""
                        cells[col_i] = val
                        max_cols = max(max_cols, col_i + 1)
                    if cells:
                        row_list = [cells.get(i, "") for i in range(max_cols)]
                        parsed_rows.append(row_list)

                if not parsed_rows:
                    sheets_out.append({"name": sname, "head": [], "rows": [], "total_rows": 0, "truncated": False})
                    continue

                head = parsed_rows[0] + [""] * max(0, max_cols - len(parsed_rows[0]))
                body = parsed_rows[1:]
                total_rows = len(body)
                truncated = total_rows > MAX_PREVIEW_ROWS
                preview_rows = [
                    r + [""] * max(0, len(head) - len(r))
                    for r in body[:MAX_PREVIEW_ROWS]
                ]
                sheets_out.append(
                    {
                        "name": sname,
                        "head": head,
                        "rows": preview_rows,
                        "total_rows": total_rows,
                        "truncated": truncated,
                    }
                )
    except (zipfile.BadZipFile, ET.ParseError, RuntimeError, OSError) as exc:
        raise ArtifactError(f"Could not read workbook: {exc}", status=422) from exc
    return sheets_out


def preview(root: Path, raw_path: str) -> dict[str, Any]:
    """Return a structured preview payload for one artifact inside `.powerpacks/`."""
    resolved, rel_path = resolve_artifact_path(root, raw_path)
    stat = resolved.stat()
    ext = resolved.suffix.lower()
    kind, _mime = ALLOWED_EXTENSIONS[ext]
    modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
    download_url = f"/api/artifact/download?path={urllib.parse.quote(rel_path, safe='')}"

    base: dict[str, Any] = {
        "path": rel_path,
        "name": resolved.name,
        "ext": ext.lstrip("."),
        "kind": kind,
        "size_bytes": stat.st_size,
        "modified_at": modified_at,
        "download_url": download_url,
    }

    try:
        if ext == ".csv":
            base["sheets"] = _parse_delimited(resolved, ",")
            return base
        if ext == ".tsv":
            base["sheets"] = _parse_delimited(resolved, "\t")
            return base
        if ext == ".xlsx":
            base["sheets"] = _parse_xlsx(resolved)
            return base

        with resolved.open("rb") as handle:
            chunk = handle.read(MAX_PREVIEW_TEXT_BYTES + 1)
    except (csv.Error, OSError) as exc:
        raise ArtifactError(f"Could not read artifact: {exc}", status=422) from exc
    truncated = len(chunk) > MAX_PREVIEW_TEXT_BYTES
    text = chunk[:MAX_PREVIEW_TEXT_BYTES].decode("utf-8", errors="replace")
    if ext == ".json" and not truncated:
        try:
            text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
        except json.JSONDecodeError:
            pass
    base["text"] = text
    base["truncated"] = truncated
    return base


def read_bytes(root: Path, raw_path: str) -> tuple[bytes, str, str]:
    """Return `(bytes, content_type, filename)` for downloading a verified artifact."""
    resolved, _rel_path = resolve_artifact_path(root, raw_path)
    size = resolved.stat().st_size
    if size > MAX_DOWNLOAD_BYTES:
        raise ArtifactError("Artifact exceeds download size limit", status=413)
    ext = resolved.suffix.lower()
    _kind, mime = ALLOWED_EXTENSIONS[ext]
    safe_name = resolved.name.replace('"', "").replace("\n", "").replace("\r", "")
    return resolved.read_bytes(), mime, safe_name
