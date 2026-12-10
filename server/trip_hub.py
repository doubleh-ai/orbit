"""Multi-person Trip Co-op Hub: PDF/Photo Stub Vault, Pure-Stdlib PDF Parser, Google Drive Backup, Unfinished Todos & Shared Memo."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

from . import agent_brain, config, ops, timezones, travel
from .security import hash_password, verify_password

ALLOWED_VAULT_MIMES = {
    "application/pdf": "pdf",
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}
DOC_KINDS = ("flight", "train", "hotel", "ticket", "visa", "insurance", "receipt", "other")
TODO_STAGES = ("pre_trip", "booking", "on_trip", "return")
MAX_PDF_BYTES = 15 * 1024 * 1024
MAX_VAULT_IMAGE_BYTES = 8 * 1024 * 1024
_MAX_PDF_STREAMS = 48
_MAX_DECOMPRESSED_STREAM = 6 * 1024 * 1024


def _now() -> int:
    return int(time.time())


def parse_data_url(data_url: str, fallback_mime: str = "") -> tuple[str, bytes]:
    raw_str = (data_url or "").strip()
    if raw_str.startswith("data:"):
        header, _, b64_part = raw_str.partition(",")
        mime = header[5:].split(";")[0].strip().lower() or fallback_mime.lower()
    else:
        mime = fallback_mime.lower()
        b64_part = raw_str
    if not b64_part:
        raise ValueError("empty file payload")
    try:
        data = base64.b64decode(b64_part, validate=False)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid base64 payload") from exc
    return mime, data


def verify_vault_bytes(raw: bytes, declared_mime: str = "", filename: str = "") -> tuple[str, str]:
    """Validate PDF or image magic bytes and return (canonical_mime, ext)."""
    if not raw:
        raise ValueError("empty file")
    mime = (declared_mime or "").strip().lower()
    fn_low = (filename or "").strip().lower()
    head = raw.lstrip()[:16]
    if head.startswith(b"%PDF-") or mime == "application/pdf" or fn_low.endswith(".pdf"):
        if not raw.lstrip()[:5].startswith(b"%PDF-"):
            raise ValueError("invalid PDF header")
        if len(raw) > MAX_PDF_BYTES:
            raise ValueError("PDF exceeds 15 MiB limit")
        return "application/pdf", "pdf"

    if not mime or mime not in agent_brain.ALLOWED_IMAGE_MIMES:
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif raw.startswith(b"\xff\xd8"):
            mime = "image/jpeg"
        elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            mime = "image/webp"
        else:
            raise ValueError("unsupported file format (use PDF, PNG, JPEG, or WebP)")

    if len(raw) > MAX_VAULT_IMAGE_BYTES:
        raise ValueError("image exceeds 8 MiB limit")
    # Validate dimensions using agent_brain parsers with 8 MiB allowance
    parsers = {
        "image/png": agent_brain._png_dimensions,
        "image/jpeg": agent_brain._jpeg_dimensions,
        "image/webp": agent_brain._webp_dimensions,
    }
    dims = parsers[mime](raw)
    if dims is None:
        raise ValueError("corrupted image header")
    w, h = dims
    if not (0 < w <= agent_brain.MAX_IMAGE_DIMENSION and 0 < h <= agent_brain.MAX_IMAGE_DIMENSION):
        raise ValueError("image dimensions exceed limit")
    return mime, ALLOWED_VAULT_MIMES[mime]


# ---------- Pure-Stdlib PDF Text & Embedded Scan Extractor ----------

_PDF_STREAM_RE = re.compile(rb"(\<\<.*?\>\>)\s*stream(?:\r\n|\n)(.*?)(?:\r\n|\n)?endstream", re.DOTALL)
_BFCHAR_BLOCK_RE = re.compile(rb"beginbfchar(.*?)endbfchar", re.DOTALL)
_BFRANGE_BLOCK_RE = re.compile(rb"beginbfrange(.*?)endbfrange", re.DOTALL)
_HEX_PAIR_RE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>")
_BFRANGE_LINE_RE = re.compile(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[(.*?)\])", re.DOTALL)
_BT_ET_RE = re.compile(rb"BT\b(.*?)ET\b", re.DOTALL)
_TJ_ARRAY_RE = re.compile(rb"\[(.*?)\]\s*TJ\b", re.DOTALL)
_TJ_SINGLE_RE = re.compile(rb"(\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>)\s*(?:Tj|'|\"|\bT\*)")
_TOKEN_IN_ARRAY_RE = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>|-?\d+(?:\.\d+)?")


def _decode_utf16be_hex(hex_bytes: bytes) -> str:
    clean = re.sub(rb"\s+", b"", hex_bytes)
    if not clean:
        return ""
    if len(clean) % 2 == 1:
        clean = b"0" + clean
    raw = bytes.fromhex(clean.decode("ascii"))
    if len(raw) >= 2 and len(raw) % 2 == 0:
        try:
            return raw.decode("utf-16-be", errors="ignore")
        except Exception:
            pass
    return raw.decode("latin-1", errors="ignore")


def _parse_cmap(stream_bytes: bytes, cmap: dict[tuple[int, int], str]) -> None:
    if b"beginbfchar" not in stream_bytes and b"beginbfrange" not in stream_bytes:
        return
    for blk in _BFCHAR_BLOCK_RE.findall(stream_bytes):
        for src_h, dst_h in _HEX_PAIR_RE.findall(blk):
            s_clean = re.sub(rb"\s+", b"", src_h)
            if not s_clean:
                continue
            byte_len = max(1, (len(s_clean) + 1) // 2)
            code = int(s_clean, 16)
            val = _decode_utf16be_hex(dst_h)
            if val:
                cmap[(byte_len, code)] = val
    for blk in _BFRANGE_BLOCK_RE.findall(stream_bytes):
        for lo_h, hi_h, base_h, arr_h in _BFRANGE_LINE_RE.findall(blk):
            lo_c = re.sub(rb"\s+", b"", lo_h)
            hi_c = re.sub(rb"\s+", b"", hi_h)
            if not lo_c or not hi_c:
                continue
            byte_len = max(1, (len(lo_c) + 1) // 2)
            lo, hi = int(lo_c, 16), int(hi_c, 16)
            if hi < lo or (hi - lo) > 2048:
                continue
            if base_h:
                base_str = _decode_utf16be_hex(base_h)
                if len(base_str) == 1:
                    base_cp = ord(base_str)
                    for offset in range(hi - lo + 1):
                        cmap[(byte_len, lo + offset)] = chr(base_cp + offset)
            elif arr_h:
                items = re.findall(rb"<([0-9A-Fa-f]+)>", arr_h)
                for offset, item_h in enumerate(items[: hi - lo + 1]):
                    val = _decode_utf16be_hex(item_h)
                    if val:
                        cmap[(byte_len, lo + offset)] = val


def _unescape_pdf_literal(inner: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if ch != 0x5C:  # '\\'
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        esc = inner[i]
        if esc == ord("n"):
            out.append(0x0A)
            i += 1
        elif esc == ord("r"):
            out.append(0x0D)
            i += 1
        elif esc == ord("t"):
            out.append(0x09)
            i += 1
        elif esc in (ord("b"), ord("f")):
            i += 1
        elif esc in (0x0A, 0x0D):
            if esc == 0x0D and i + 1 < n and inner[i + 1] == 0x0A:
                i += 2
            else:
                i += 1
        elif 0x30 <= esc <= 0x37:
            oct_digits = bytes([esc])
            i += 1
            for _ in range(2):
                if i < n and 0x30 <= inner[i] <= 0x37:
                    oct_digits += bytes([inner[i]])
                    i += 1
                else:
                    break
            out.append(int(oct_digits, 8) & 0xFF)
        else:
            out.append(esc)
            i += 1
    return bytes(out)


def _decode_pdf_token(tok: bytes, cmap: dict[tuple[int, int], str]) -> str:
    if tok.startswith(b"<") and tok.endswith(b">"):
        h = re.sub(rb"\s+", b"", tok[1:-1])
        if not h:
            return ""
        if len(h) % 2 == 1:
            h += b"0"
        raw = bytes.fromhex(h.decode("ascii"))
    elif tok.startswith(b"(") and tok.endswith(b")"):
        raw = _unescape_pdf_literal(tok[1:-1])
    else:
        return ""

    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="ignore")
    if cmap:
        has_2byte = any(bl == 2 for bl, _ in cmap)
        if has_2byte and len(raw) >= 2 and len(raw) % 2 == 0:
            chars = []
            matched = 0
            for idx in range(0, len(raw), 2):
                code2 = (raw[idx] << 8) | raw[idx + 1]
                mapped = cmap.get((2, code2))
                if mapped is not None:
                    chars.append(mapped)
                    matched += 1
                elif 32 <= code2 <= 126:
                    chars.append(chr(code2))
            if matched > 0:
                return "".join(chars)
        chars1 = []
        matched1 = 0
        for b_val in raw:
            mapped1 = cmap.get((1, b_val))
            if mapped1 is not None:
                chars1.append(mapped1)
                matched1 += 1
            elif 32 <= b_val <= 126:
                chars1.append(chr(b_val))
        if matched1 > 0:
            return "".join(chars1)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="ignore")


def _inflate_pdf_stream(dict_bytes: bytes, body: bytes) -> bytes | None:
    if b"/Image" in dict_bytes or b"/DCTDecode" in dict_bytes or b"/JPXDecode" in dict_bytes:
        return None
    if b"/FlateDecode" in dict_bytes:
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                dobj = zlib.decompressobj(wbits)
                out = dobj.decompress(body, _MAX_DECOMPRESSED_STREAM)
                return out
            except zlib.error:
                continue
        return None
    if b"/Filter" not in dict_bytes and len(body) <= _MAX_DECOMPRESSED_STREAM:
        return body
    return None


def extract_pdf_text(raw: bytes, max_chars: int = 8000) -> str:
    """Extract readable UTF-8 text (ASCII + /ToUnicode CJK) from a PDF using pure Python stdlib."""
    if not raw or not raw.lstrip()[:5].startswith(b"%PDF-"):
        return ""
    inflated: list[bytes] = []
    cmap: dict[tuple[int, int], str] = {}
    for idx, m in enumerate(_PDF_STREAM_RE.finditer(raw)):
        if idx >= _MAX_PDF_STREAMS:
            break
        dec = _inflate_pdf_stream(m.group(1), m.group(2))
        if dec:
            _parse_cmap(dec, cmap)
            inflated.append(dec)

    lines: list[str] = []
    for stream in inflated:
        if b"BT" not in stream:
            continue
        for block in _BT_ET_RE.findall(stream):
            pieces: list[str] = []
            pos = 0
            # Walk TJ arrays and Tj singles in stream order
            events: list[tuple[int, str, bytes]] = []
            for am in _TJ_ARRAY_RE.finditer(block):
                events.append((am.start(), "arr", am.group(1)))
            for sm in _TJ_SINGLE_RE.finditer(block):
                # Skip tokens inside an already matched TJ array
                events.append((sm.start(), "tok", sm.group(1)))
            events.sort(key=lambda x: x[0])
            arr_spans = [(am.start(), am.end()) for am in _TJ_ARRAY_RE.finditer(block)]
            for start_pos, kind, payload in events:
                if kind == "tok" and any(a <= start_pos < b for a, b in arr_spans):
                    continue
                if kind == "tok":
                    s = _decode_pdf_token(payload, cmap)
                    if s:
                        pieces.append(s)
                else:
                    sub: list[str] = []
                    for tok in _TOKEN_IN_ARRAY_RE.findall(payload):
                        if tok.startswith((b"(", b"<")):
                            s = _decode_pdf_token(tok, cmap)
                            if s:
                                sub.append(s)
                        else:
                            try:
                                kern = float(tok)
                                if kern < -180:
                                    sub.append(" ")
                            except ValueError:
                                pass
                    if sub:
                        pieces.append("".join(sub))
            joined = "".join(pieces).strip()
            if joined:
                lines.append(joined)
            pos += 1

    # Also inspect uncompressed literal strings (e.g. /Title or simple PDF generators without streams)
    if not lines:
        for lit in re.findall(rb"\(([^()]{4,200})\)", raw[:262144]):
            txt = _unescape_pdf_literal(lit)
            if txt.startswith(b"\xfe\xff"):
                s = txt[2:].decode("utf-16-be", errors="ignore").strip()
            else:
                s = txt.decode("utf-8", errors="ignore").strip()
            if len(s) >= 4 and not s.startswith(("D:20", "Identity-H", "Adobe")):
                lines.append(s)

    cleaned_lines: list[str] = []
    for ln in lines:
        norm = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", " ", ln)
        norm = re.sub(r"[ \t]{2,}", " ", norm).strip()
        if norm and (not cleaned_lines or cleaned_lines[-1] != norm):
            cleaned_lines.append(norm)
    return "\n".join(cleaned_lines)[:max_chars]


def extract_pdf_first_jpeg(raw: bytes) -> str:
    """Extract the first embedded /DCTDecode JPEG page image from a scanned PDF as a data URL."""
    for idx, m in enumerate(_PDF_STREAM_RE.finditer(raw)):
        if idx >= _MAX_PDF_STREAMS:
            break
        hdr, body = m.group(1), m.group(2).strip()
        if b"/DCTDecode" in hdr and body.startswith(b"\xff\xd8") and len(body) <= MAX_VAULT_IMAGE_BYTES:
            dims = agent_brain._jpeg_dimensions(body)
            if dims and dims[0] >= 120 and dims[1] >= 120:
                return f"data:image/jpeg;base64,{base64.b64encode(body).decode('ascii')}"
    return ""


def infer_doc_kind(filename: str, text: str = "", drafts: list[dict] | None = None) -> str:
    hay = f"{filename or ''}\n{text or ''}".lower()
    if drafts:
        first_kind = (drafts[0].get("kind") or "").lower()
        if first_kind == "stay":
            return "hotel"
        if first_kind == "transit":
            if re.search(r"新干线|高铁|动车|铁路|火车|shinkansen|\bjr\b|train|rail", hay):
                return "train"
            return "flight"
    if re.search(r"签证|visa|passport|护照", hay):
        return "visa"
    if re.search(r"保险|保单|insurance|policy", hay):
        return "insurance"
    if re.search(r"酒店|住宿|民宿|旅馆|入住|hotel|resort|inn|agoda|booking\.com|airbnb|check-in", hay):
        return "hotel"
    if re.search(r"新干线|高铁|动车|火车|铁路|shinkansen|\bjr\b|train|rail", hay):
        return "train"
    if re.search(r"航班|机票|登机|航空|航站楼|flight|boarding|airline|airways|itinerary|e-ticket|\b[a-z]{2}\d{3,4}\b", hay):
        return "flight"
    if re.search(r"门票|预约|入园|博物馆|演出|ticket|voucher|admission|pass|qr", hay):
        return "ticket"
    if re.search(r"发票|小票|收据|账单|receipt|invoice", hay):
        return "receipt"
    return "other"


# ---------- Local Trip Vault Disk Storage ----------

def _vault_project_dir(project_id: int, *, create: bool = False) -> Path:
    root = config.data_dir() / "trip_vault" / str(int(project_id))
    if create:
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
    return root


def save_vault_document(
    db,
    *,
    project_id: int,
    raw: bytes,
    mime_type: str,
    ext: str,
    original_name: str,
    title: str = "",
    doc_kind: str = "",
    trip_item_id: int | None = None,
    uploader_user_id: int | None = None,
    uploader_name: str = "",
    extracted_text: str = "",
    parsed_summary: str = "",
    visibility: str = "shared",
) -> dict[str, Any]:
    visibility = visibility if visibility in ("shared", "private") else "shared"
    sha = hashlib.sha256(raw).hexdigest()
    existing = db.execute(
        "SELECT * FROM trip_documents WHERE project_id=? AND sha256=? LIMIT 1",
        (project_id, sha),
    ).fetchone()
    if existing:
        if trip_item_id and not existing["trip_item_id"]:
            db.execute("UPDATE trip_documents SET trip_item_id=? WHERE id=?", (trip_item_id, existing["id"]))
            existing = db.execute("SELECT * FROM trip_documents WHERE id=?", (existing["id"],)).fetchone()
        return serialize_document(existing)

    doc_id = secrets.token_hex(16)
    safe_orig = re.sub(r"[\x00-\x1f/\\]+", "_", (original_name or f"voucher.{ext}").strip())[:160]
    clean_title = (title or Path(safe_orig).stem or f"Trip Voucher").strip()[:120]
    kind = doc_kind if doc_kind in DOC_KINDS else infer_doc_kind(safe_orig, extracted_text)
    rel_path = f"trip_vault/{int(project_id)}/{doc_id}.{ext}"
    folder = _vault_project_dir(project_id, create=True)
    file_path = folder / f"{doc_id}.{ext}"
    file_path.write_bytes(raw)
    try:
        os.chmod(file_path, 0o600)
    except OSError:
        pass

    now = _now()
    db.execute(
        "INSERT INTO trip_documents("
        "id,project_id,trip_item_id,uploader_user_id,uploader_name,title,doc_kind,mime_type,ext,original_name,"
        "byte_size,sha256,extracted_text,parsed_summary,storage_backend,local_rel_path,created_at,visibility"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            doc_id,
            int(project_id),
            trip_item_id,
            uploader_user_id,
            (uploader_name or "Orbit").strip()[:60],
            clean_title,
            kind,
            mime_type,
            ext,
            safe_orig,
            len(raw),
            sha,
            (extracted_text or "")[:8000],
            (parsed_summary or "")[:240],
            "local",
            rel_path,
            now,
            visibility,
        ),
    )
    row = db.execute("SELECT * FROM trip_documents WHERE id=?", (doc_id,)).fetchone()
    return serialize_document(row)


def read_vault_document_bytes(doc_row) -> tuple[bytes, Path]:
    rel = (doc_row["local_rel_path"] or "").strip()
    base = config.data_dir().resolve()
    target = (base / rel).resolve()
    if base not in target.parents or not target.is_file():
        raise FileNotFoundError("trip document file missing on disk")
    return target.read_bytes(), target


def delete_vault_file_on_disk(local_rel_path: str) -> None:
    rel = (local_rel_path or "").strip()
    if not rel:
        return
    base = config.data_dir().resolve()
    target = (base / rel).resolve()
    if base in target.parents and target.is_file():
        target.unlink(missing_ok=True)


def serialize_document(row, *, public_token: str = "") -> dict[str, Any]:
    doc_id = row["id"]
    pid = int(row["project_id"])
    if public_token:
        download_url = f"/api/public/trip-coop/{public_token}/documents/{doc_id}/file"
    else:
        download_url = f"/api/trips/{pid}/documents/{doc_id}/file"
    keys = row.keys()
    return {
        "id": doc_id,
        "project_id": pid,
        "trip_item_id": row["trip_item_id"],
        "uploader_user_id": row["uploader_user_id"],
        "visibility": (row["visibility"] if "visibility" in keys else "shared") or "shared",
        "uploader_name": row["uploader_name"] or "Orbit",
        "title": row["title"],
        "doc_kind": row["doc_kind"] if row["doc_kind"] in DOC_KINDS else "other",
        "mime_type": row["mime_type"],
        "ext": row["ext"],
        "original_name": row["original_name"],
        "byte_size": int(row["byte_size"] or 0),
        "parsed_summary": row["parsed_summary"] or "",
        "has_extracted_text": bool((row["extracted_text"] or "").strip()),
        "storage_backend": row["storage_backend"] or "local",
        "gdrive_file_id": row["gdrive_file_id"] or "",
        "gdrive_web_url": row["gdrive_web_url"] or "",
        "gdrive_synced_at": int(row["gdrive_synced_at"] or 0),
        "created_at": int(row["created_at"] or 0),
        "file_url": download_url,
    }


def vault_storage_stats(db, project_id: int, owner_uid: int) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(config.data_dir())
        total_b, free_b = int(usage.total), int(usage.free)
    except OSError:
        total_b, free_b = 0, 0
    trip_row = db.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(SUM(byte_size), 0) AS bytes FROM trip_documents WHERE project_id=?",
        (project_id,),
    ).fetchone()
    acct_row = db.execute(
        "SELECT COALESCE(SUM(d.byte_size), 0) AS bytes FROM trip_documents d "
        "JOIN projects p ON p.id=d.project_id WHERE p.owner_id=?",
        (owner_uid,),
    ).fetchone()
    return {
        "server_total_bytes": total_b,
        "server_free_bytes": free_b,
        "trip_doc_count": int(trip_row["cnt"] or 0),
        "trip_used_bytes": int(trip_row["bytes"] or 0),
        "account_used_bytes": int(acct_row["bytes"] or 0),
        "gdrive": get_gdrive_config_public(db, owner_uid),
    }


# ---------- Optional Google Drive Backup Connector ----------

def extract_gdrive_folder_id(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    m = re.search(r"/folders/([A-Za-z0-9_-]{10,120})", val)
    if m:
        return m.group(1)
    m_q = re.search(r"[?&]id=([A-Za-z0-9_-]{10,120})", val)
    if m_q:
        return m_q.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{10,120}", val):
        return val
    raise ValueError("invalid Google Drive Folder ID or URL")


def get_gdrive_config_public(db, user_id: int) -> dict[str, Any]:
    row = db.execute("SELECT * FROM user_gdrive_configs WHERE user_id=?", (user_id,)).fetchone()
    if not row:
        return {
            "configured": False,
            "auth_mode": "oauth_refresh",
            "folder_id": "",
            "folder_name": "",
            "auto_sync": False,
            "last_sync_at": 0,
            "last_error": "",
        }
    creds = {}
    try:
        creds = json.loads(row["credentials_json"] or "{}")
    except ValueError:
        pass
    has_creds = bool(
        (row["auth_mode"] == "access_token" and creds.get("access_token"))
        or (
            row["auth_mode"] == "oauth_refresh"
            and creds.get("client_id")
            and creds.get("client_secret")
            and creds.get("refresh_token")
        )
    )
    return {
        "configured": has_creds,
        "auth_mode": row["auth_mode"] or "oauth_refresh",
        "folder_id": row["folder_id"] or "",
        "folder_name": row["folder_name"] or "",
        "auto_sync": bool(row["auto_sync"]),
        "last_sync_at": int(row["last_sync_at"] or 0),
        "last_error": row["last_error"] or "",
    }


def save_gdrive_config(
    db,
    user_id: int,
    *,
    auth_mode: str,
    folder_input: str,
    folder_name: str,
    auto_sync: bool,
    client_id: str = "",
    client_secret: str = "",
    refresh_token: str = "",
    access_token: str = "",
) -> dict[str, Any]:
    folder_id = extract_gdrive_folder_id(folder_input)
    existing = db.execute("SELECT credentials_json FROM user_gdrive_configs WHERE user_id=?", (user_id,)).fetchone()
    creds: dict[str, str] = {}
    if existing:
        try:
            creds = json.loads(existing["credentials_json"] or "{}")
        except ValueError:
            creds = {}
    if client_id.strip():
        creds["client_id"] = client_id.strip()
    if client_secret.strip():
        creds["client_secret"] = client_secret.strip()
    if refresh_token.strip():
        creds["refresh_token"] = refresh_token.strip()
    if access_token.strip():
        creds["access_token"] = access_token.strip()

    now = _now()
    db.execute(
        "INSERT INTO user_gdrive_configs(user_id,auth_mode,credentials_json,folder_id,folder_name,auto_sync,last_error,updated_at) "
        "VALUES(?,?,?,?,?,?, '', ?) "
        "ON CONFLICT(user_id) DO UPDATE SET auth_mode=excluded.auth_mode, credentials_json=excluded.credentials_json, "
        "folder_id=excluded.folder_id, folder_name=excluded.folder_name, auto_sync=excluded.auto_sync, "
        "last_error='', updated_at=excluded.updated_at",
        (user_id, auth_mode, json.dumps(creds, ensure_ascii=False), folder_id, folder_name.strip()[:80], int(auto_sync), now),
    )
    return get_gdrive_config_public(db, user_id)


def _gdrive_opener(db):
    cfg = ops.get_llm_config(db)
    proxy = cfg.get("effective_proxy") or os.getenv("HTTPS_PROXY") or os.getenv("HTTP_PROXY") or ""
    if proxy:
        handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        return urllib.request.build_opener(handler)
    return urllib.request.build_opener()


def _obtain_gdrive_access_token(opener, auth_mode: str, creds: dict[str, str]) -> str:
    if auth_mode == "access_token":
        tok = (creds.get("access_token") or "").strip()
        if not tok:
            raise RuntimeError("missing Google Drive access_token")
        return tok
    cid = (creds.get("client_id") or "").strip()
    csec = (creds.get("client_secret") or "").strip()
    rtok = (creds.get("refresh_token") or "").strip()
    if not (cid and csec and rtok):
        raise RuntimeError("missing Google OAuth client_id / client_secret / refresh_token")
    form = urllib.parse.urlencode({
        "client_id": cid,
        "client_secret": csec,
        "refresh_token": rtok,
        "grant_type": "refresh_token",
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with opener.open(req, timeout=15.0) as resp:
        payload = json.loads(resp.read(65536).decode("utf-8"))
    tok = str(payload.get("access_token") or "").strip()
    if not tok:
        raise RuntimeError("Google OAuth token response missing access_token")
    return tok


def sync_doc_to_gdrive(db, owner_uid: int, doc_row) -> dict[str, Any]:
    cfg_row = db.execute("SELECT * FROM user_gdrive_configs WHERE user_id=?", (owner_uid,)).fetchone()
    if not cfg_row:
        raise RuntimeError("Google Drive not configured")
    creds = json.loads(cfg_row["credentials_json"] or "{}")
    raw_bytes, _ = read_vault_document_bytes(doc_row)
    opener = _gdrive_opener(db)
    now = _now()
    try:
        token = _obtain_gdrive_access_token(opener, cfg_row["auth_mode"], creds)
        meta: dict[str, Any] = {"name": doc_row["original_name"] or f"{doc_row['title']}.{doc_row['ext']}"}
        if cfg_row["folder_id"]:
            meta["parents"] = [cfg_row["folder_id"]]
        boundary = f"OrbitDriveBoundary{secrets.token_hex(8)}"
        body = (
            f"--{boundary}\r\n"
            "Content-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(meta, ensure_ascii=False)}\r\n"
            f"--{boundary}\r\n"
            f"Content-Type: {doc_row['mime_type']}\r\n\r\n"
        ).encode("utf-8") + raw_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,webViewLink",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            },
            method="POST",
        )
        with opener.open(req, timeout=35.0) as resp:
            uploaded = json.loads(resp.read(65536).decode("utf-8"))
        file_id = str(uploaded.get("id") or "").strip()
        web_url = str(uploaded.get("webViewLink") or (f"https://drive.google.com/file/d/{file_id}/view" if file_id else "")).strip()
        if not file_id:
            raise RuntimeError("Google Drive upload returned empty file id")
        db.execute(
            "UPDATE trip_documents SET storage_backend='local+gdrive', gdrive_file_id=?, gdrive_web_url=?, gdrive_synced_at=? WHERE id=?",
            (file_id, web_url, now, doc_row["id"]),
        )
        db.execute(
            "UPDATE user_gdrive_configs SET last_sync_at=?, last_error='' WHERE user_id=?",
            (now, owner_uid),
        )
        updated = db.execute("SELECT * FROM trip_documents WHERE id=?", (doc_row["id"],)).fetchone()
        return serialize_document(updated)
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, RuntimeError, OSError, ValueError) as exc:
        err_msg = str(exc)[:200]
        if isinstance(exc, urllib.error.HTTPError) and exc.fp:
            try:
                err_msg = f"HTTP {exc.code}: {exc.fp.read(400).decode('utf-8', 'replace')}"[:200]
            except Exception:
                pass
        db.execute("UPDATE user_gdrive_configs SET last_error=? WHERE user_id=?", (err_msg, owner_uid))
        raise RuntimeError(err_msg) from exc


# ---------- Todos, Shared Memo & Co-op Settings ----------

def ensure_coop_token(db, project_id: int) -> str:
    row = db.execute("SELECT coop_token FROM projects WHERE id=?", (project_id,)).fetchone()
    tok = (row["coop_token"] if row and "coop_token" in row.keys() else "") or ""
    if not tok:
        tok = secrets.token_urlsafe(16)
        db.execute("UPDATE projects SET coop_token=? WHERE id=?", (tok, project_id))
    return tok


def serialize_todo(row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "project_id": int(row["project_id"]),
        "title": row["title"],
        "stage": row["stage"] if row["stage"] in TODO_STAGES else "pre_trip",
        "assignee": row["assignee"] or "",
        "due_date": row["due_date"] or "",
        "done": bool(row["done"]),
        "note": row["note"] or "",
        "created_by": row["created_by"] or "",
        "created_at": int(row["created_at"] or 0),
        "updated_at": int(row["updated_at"] or 0),
    }


def coop_settings_dict(project_row) -> dict[str, Any]:
    keys = project_row.keys()
    tok = project_row["coop_token"] if "coop_token" in keys else ""
    enabled = bool(project_row["coop_enabled"]) if "coop_enabled" in keys else False
    allow_write = bool(project_row["coop_allow_write"]) if "coop_allow_write" in keys else True
    has_passcode = bool(project_row["coop_passcode_hash"]) if "coop_passcode_hash" in keys else False
    inc_vault = bool(project_row["coop_include_vault"]) if "coop_include_vault" in keys else True
    inc_memo = bool(project_row["coop_include_memo"]) if "coop_include_memo" in keys else True
    return {
        "enabled": enabled,
        "token": tok,
        "share_path": f"/?trip_coop={tok}" if tok else "",
        "allow_write": allow_write,
        "has_passcode": has_passcode,
        "include_vault": inc_vault,
        "include_memo": inc_memo,
    }


def build_trip_hub_state(db, project_row, *, viewer_is_owner: bool = False, viewer_uid: int | None = None) -> dict[str, Any]:
    pid = int(project_row["id"])
    owner_uid = int(project_row["owner_id"])
    ensure_coop_token(db, pid)
    refreshed = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    docs = [
        serialize_document(r)
        for r in db.execute(
            "SELECT * FROM trip_documents WHERE project_id=? "
            "AND (COALESCE(visibility,'shared')='shared' OR uploader_user_id=?) "
            "ORDER BY created_at DESC, id DESC",
            (pid, viewer_uid if viewer_uid is not None else -1),
        ).fetchall()
    ]
    todos = [
        serialize_todo(r)
        for r in db.execute(
            "SELECT * FROM trip_todos WHERE project_id=? ORDER BY done ASC, "
            "CASE stage WHEN 'pre_trip' THEN 0 WHEN 'booking' THEN 1 WHEN 'on_trip' THEN 2 ELSE 3 END, id ASC",
            (pid,),
        ).fetchall()
    ]
    keys = refreshed.keys()
    return {
        "project_id": pid,
        "documents": docs,
        "todos": todos,
        "memo": {
            "body_md": refreshed["trip_memo_md"] if "trip_memo_md" in keys else "",
            "updated_by": refreshed["trip_memo_updated_by"] if "trip_memo_updated_by" in keys else "",
            "updated_at": int(refreshed["trip_memo_updated_at"] or 0) if "trip_memo_updated_at" in keys else 0,
        },
        "coop": coop_settings_dict(refreshed),
        "storage": vault_storage_stats(db, pid, owner_uid),
        "can_manage_coop": viewer_is_owner,
    }


def check_coop_access(db, token: str, supplied_passcode: str = "", *, require_write: bool = False):
    tok = (token or "").strip()
    if not tok:
        return 404, {"detail": "trip share not found"}, None
    row = db.execute(
        "SELECT p.* FROM projects p JOIN users u ON u.id=p.owner_id "
        "WHERE p.coop_token=? AND p.domain='trip' AND p.coop_enabled=1 AND u.is_active=1",
        (tok,),
    ).fetchone()
    if not row:
        return 404, {"detail": "trip share not found or disabled"}, None
    p_hash = row["coop_passcode_hash"] or ""
    if p_hash:
        code = (supplied_passcode or "").strip()
        if not code:
            return 200, {
                "locked": True,
                "title": {"zh": row["name_zh"], "en": row["name_en"]},
                "destination": {"zh": row["destination_zh"], "en": row["destination_en"]},
            }, None
        if not verify_password(code, p_hash):
            return 401, {"detail": "invalid passcode"}, None
    if require_write and not bool(row["coop_allow_write"]):
        return 403, {"detail": "this shared trip is read-only"}, None
    return 200, {}, row


def update_coop_settings(
    db,
    project_id: int,
    *,
    enabled: bool | None = None,
    allow_write: bool | None = None,
    include_vault: bool | None = None,
    include_memo: bool | None = None,
    passcode: str | None = None,
    clear_passcode: bool = False,
    rotate_token: bool = False,
) -> dict[str, Any]:
    ensure_coop_token(db, project_id)
    cur = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    next_tok = secrets.token_urlsafe(16) if rotate_token else cur["coop_token"]
    next_en = int(enabled) if enabled is not None else int(cur["coop_enabled"] or 0)
    next_wr = int(allow_write) if allow_write is not None else int(cur["coop_allow_write"] if cur["coop_allow_write"] is not None else 1)
    next_v = int(include_vault) if include_vault is not None else int(cur["coop_include_vault"] if cur["coop_include_vault"] is not None else 1)
    next_m = int(include_memo) if include_memo is not None else int(cur["coop_include_memo"] if cur["coop_include_memo"] is not None else 1)
    p_hash = cur["coop_passcode_hash"] or ""
    if clear_passcode:
        p_hash = ""
    elif passcode is not None and passcode.strip():
        if len(passcode.strip()) < 4:
            raise ValueError("passcode must be at least 4 characters")
        p_hash = hash_password(passcode.strip())
    db.execute(
        "UPDATE projects SET coop_token=?, coop_enabled=?, coop_allow_write=?, coop_include_vault=?, "
        "coop_include_memo=?, coop_passcode_hash=?, updated_at=? WHERE id=?",
        (next_tok, next_en, next_wr, next_v, next_m, p_hash, _now(), project_id),
    )
    updated = db.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    return coop_settings_dict(updated)


def build_public_trip_coop_payload(db, project_row, token: str) -> dict[str, Any]:
    pid = int(project_row["id"])
    items_rows = db.execute(
        "SELECT * FROM trip_items WHERE project_id=? AND kind IN ('transit','stay','activity') "
        "ORDER BY day_index ASC, start_time ASC, id ASC",
        (pid,),
    ).fetchall()
    items = [
        {
            "id": int(r["id"]),
            "day": int(r["day_index"] or 1),
            "end_day": int(r["end_day"] or 0) if "end_day" in r.keys() else 0,
            "kind": r["kind"],
            "start": r["start_time"] or "",
            "end": r["end_time"] or "",
            "origin_tz": r["origin_tz"] or "",
            "dest_tz": r["dest_tz"] or project_row["timezone"],
            "day_offset": int(r["day_offset"] or 0),
            "badge": r["code_badge"] or "",
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "meta": {"zh": r["meta_zh"] or "", "en": r["meta_en"] or ""},
            "who": r["assignee"] or "",
            "travelers": travel.parse_travelers_json(r["travelers_json"] if "travelers_json" in r.keys() else "[]"),
        }
        for r in items_rows
    ]
    members = [
        {"username": r["username"], "display_name": r["display_name"], "role": r["role"]}
        for r in db.execute(
            "SELECT u.username, u.display_name, m.role FROM project_members m "
            "JOIN users u ON u.id=m.user_id WHERE m.project_id=? ORDER BY (m.role='owner') DESC, u.id ASC",
            (pid,),
        ).fetchall()
    ]
    companions_raw = project_row["companions_json"] if "companions_json" in project_row.keys() else "[]"
    travelers = travel.merge_trip_travelers(members, companions_raw)
    convergences = travel.compute_trip_convergences(dict(project_row), [dict(r) for r in items_rows], travelers)
    inc_vault = bool(project_row["coop_include_vault"])
    inc_memo = bool(project_row["coop_include_memo"])
    docs = (
        [
            serialize_document(r, public_token=token)
            for r in db.execute(
                "SELECT * FROM trip_documents WHERE project_id=? AND COALESCE(visibility,'shared')='shared' "
                "ORDER BY created_at DESC, id DESC",
                (pid,),
            ).fetchall()
        ]
        if inc_vault
        else []
    )
    todos = (
        [
            serialize_todo(r)
            for r in db.execute(
                "SELECT * FROM trip_todos WHERE project_id=? ORDER BY done ASC, "
                "CASE stage WHEN 'pre_trip' THEN 0 WHEN 'booking' THEN 1 WHEN 'on_trip' THEN 2 ELSE 3 END, id ASC",
                (pid,),
            ).fetchall()
        ]
        if inc_memo
        else []
    )
    memo = (
        {
            "body_md": project_row["trip_memo_md"] or "",
            "updated_by": project_row["trip_memo_updated_by"] or "",
            "updated_at": int(project_row["trip_memo_updated_at"] or 0),
        }
        if inc_memo
        else {"body_md": "", "updated_by": "", "updated_at": 0}
    )
    # Also attach linked ledger share token if the trip's ledger has sharing enabled
    ledger_row = db.execute(
        "SELECT share_token, share_enabled FROM ledgers WHERE project_id=? LIMIT 1",
        (pid,),
    ).fetchone()
    linked_ledger_path = (
        f"/?ledger={ledger_row['share_token']}"
        if (ledger_row and bool(ledger_row["share_enabled"]) and ledger_row["share_token"])
        else ""
    )
    return {
        "locked": False,
        "allow_write": bool(project_row["coop_allow_write"]),
        "include_vault": inc_vault,
        "include_memo": inc_memo,
        "linked_ledger_path": linked_ledger_path,
        "trip": {
            "id": pid,
            "name": {"zh": project_row["name_zh"], "en": project_row["name_en"]},
            "destination": {"zh": project_row["destination_zh"], "en": project_row["destination_en"]},
            "timezone": project_row["timezone"],
            "tz_offset": timezones.offset_label(project_row["timezone"]),
            "start_date": project_row["start_date"] or "",
            "end_date": project_row["end_date"] or "",
            "members": members,
            "travelers": travelers,
        },
        "items": items,
        "convergences": convergences,
        "documents": docs,
        "todos": todos,
        "memo": memo,
    }
