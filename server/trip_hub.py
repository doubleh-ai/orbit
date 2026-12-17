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
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any, Callable

from . import trip_changes, trip_status

from . import agent_brain, chat_vouchers, config, ops, timezones, travel, trip_document_links as links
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

_PDF_NUM = rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_TEXT_MOVE = re.compile(rb"(?<!\S)((?:" + _PDF_NUM + rb"\s+){6})Tm\b|(?<!\S)(" + _PDF_NUM
                        + rb")\s+(" + _PDF_NUM + rb")\s+T[dD]\b|(?<!\S)T\*(?!\S)")


def _pdf_line_move(operations, y):
    """Track PDF text-line positions between shown strings, leaving same-baseline fragments together."""
    moved = False
    for match in _TEXT_MOVE.finditer(operations):
        if match[1]:
            new_y = float(match[1].split()[-1])
            moved |= y is not None and abs(y - new_y) > 0.01
            y = new_y
        elif match[3]:
            dy = float(match[3])
            moved |= abs(dy) > 0.01
            y = None if y is None else y + dy
        else:
            moved, y = True, None
    return moved, y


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
            last_end, baseline = 0, 0.0
            # Walk TJ arrays and Tj singles in stream order
            events: list[tuple[int, int, str, bytes]] = []
            for am in _TJ_ARRAY_RE.finditer(block):
                events.append((am.start(), am.end(), "arr", am.group(1)))
            for sm in _TJ_SINGLE_RE.finditer(block):
                # Skip tokens inside an already matched TJ array
                events.append((sm.start(), sm.end(), "tok", sm.group(1)))
            events.sort(key=lambda x: x[0])
            arr_spans = [(am.start(), am.end()) for am in _TJ_ARRAY_RE.finditer(block)]
            for start_pos, end_pos, kind, payload in events:
                if kind == "tok" and any(a <= start_pos < b for a, b in arr_spans):
                    continue
                moved, baseline = _pdf_line_move(block[last_end:start_pos], baseline)
                if pieces and (moved or block[end_pos - 1:end_pos] in (b"'", b'"')):
                    pieces.append("\n")
                last_end = end_pos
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


def extract_pdf_jpegs(raw: bytes, *, limit: int = 4) -> list[str]:
    """Collect distinct JPEG page images in stream order, within the image byte budget."""
    images, seen = [], set()
    remaining = MAX_VAULT_IMAGE_BYTES
    for idx, m in enumerate(_PDF_STREAM_RE.finditer(raw)):
        if idx >= _MAX_PDF_STREAMS or len(images) >= limit:
            break
        hdr, body = m.group(1), m.group(2).strip()
        if b"/DCTDecode" not in hdr or not body.startswith(b"\xff\xd8") or len(body) > remaining:
            continue
        dims = agent_brain._jpeg_dimensions(body)
        if not dims or min(dims) < 120:
            continue
        digest = hashlib.sha256(body).digest()
        if digest not in seen:
            seen.add(digest)
            remaining -= len(body)
            images.append(f"data:image/jpeg;base64,{base64.b64encode(body).decode('ascii')}")
    return images


def extract_pdf_first_jpeg(raw: bytes) -> str:
    images = extract_pdf_jpegs(raw, limit=1)
    return images[0] if images else ""


def infer_doc_kind(filename: str, text: str = "", drafts: list[dict] | None = None) -> str:
    hay = f"{filename or ''}\n{text or ''}".lower()
    if drafts:
        first_kind = (drafts[0].get("kind") or "").lower()
        if first_kind == "stay":
            return "hotel"
        if first_kind in ("transit", "train", "rail", "flight"):
            modes = {trip_status.is_rail(d) for d in drafts if d.get("kind") in ("transit", "train", "rail", "flight")}
            if len(modes) > 1:
                return "ticket"
            if True in modes:
                return "train"
            # A mention of the onward train in a flight receipt does not change the booked leg.
            if not (drafts[0].get("badge") or drafts[0].get("origin_code")) and travel.is_rail_transit(hay):
                return "train"
            return "flight"
    if re.search(r"签证|visa|passport|护照", hay):
        return "visa"
    if re.search(r"保险|保单|insurance|policy", hay):
        return "insurance"
    if re.search(r"酒店|住宿|民宿|旅馆|入住|hotel|resort|inn|agoda|booking\.com|airbnb|check-in", hay):
        return "hotel"
    if travel.is_rail_transit(hay) or re.search(r"新干线|高铁|动车|火车|铁路|shinkansen|\bjr\b|train|rail", hay):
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


def document_visibility(db, uid: int | None, override: str | None = None) -> str:
    if uid is None:
        return "shared"  # A public-link guest has no private account vault.
    if override is not None:
        if override not in ("shared", "private"):
            raise ValueError("invalid document visibility")
        return override
    row = db.execute("SELECT trip_document_visibility FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        raise ValueError("uploader account is unavailable")
    return row[0]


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
    trip_item_ids=(),
    uploader_user_id: int | None = None,
    uploader_name: str = "",
    extracted_text: str = "",
    parsed_summary: str = "",
    visibility: str | None = None,
    on_new_file: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    ids = links.validate_items(db, project_id, ([trip_item_id] if trip_item_id is not None else []) + list(trip_item_ids))
    visibility = document_visibility(db, uploader_user_id, visibility)
    safe_orig = re.sub(r"[\x00-\x1f/\\]+", "_", (original_name or f"voucher.{ext}").strip())[:160]
    sha = hashlib.sha256(raw).hexdigest()
    existing = db.execute(
        "SELECT * FROM trip_documents WHERE project_id=? AND sha256=? AND original_name=? "
        "AND uploader_user_id IS ? AND COALESCE(visibility,'shared')=? "
        "AND (uploader_user_id IS NOT NULL OR uploader_name=?) ORDER BY created_at,id LIMIT 1",
        (project_id, sha, safe_orig, uploader_user_id, visibility, (uploader_name or "Orbit").strip()[:60]),
    ).fetchone()
    if existing:
        ids = links.append_items(db, project_id, existing["id"], ids)
        return serialize_document(existing, linked_ids=ids)

    doc_id = secrets.token_hex(16)
    clean_title = (title or Path(safe_orig).stem or f"Trip Voucher").strip()[:120]
    kind = doc_kind if doc_kind in DOC_KINDS else infer_doc_kind(safe_orig, extracted_text)
    rel_path = f"trip_vault/{int(project_id)}/{doc_id}.{ext}"
    folder = _vault_project_dir(project_id, create=True)
    file_path = folder / f"{doc_id}.{ext}"
    with file_path.open("xb") as file:
        if on_new_file is not None:
            on_new_file(rel_path)
        file.write(raw)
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
            ids[0] if ids else None,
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
    return serialize_document(row, linked_ids=links.append_items(db, project_id, doc_id, ids))


def archive_chat_original(db, project_id, att, raw, extracted, uploader_name, *, visibility=None,
                          trip_item_id=None, trip_item_ids=(), manual=False, doc_kind=None):
    """One archive per chat attachment and trip, even after the owner changes sharing later."""
    uid = att["user_id"]
    link = db.execute("SELECT document_id FROM chat_trip_archives WHERE attachment_id=? AND project_id=?",
                      (att["id"], project_id)).fetchone()
    existing = None
    if link:
        existing = db.execute("SELECT * FROM trip_documents WHERE id=? AND project_id=? AND uploader_user_id=?",
                              (link[0], project_id, uid)).fetchone()
        if not existing and not manual:
            # Confirming an old itinerary proposal must not recreate a deleted original.
            return None
    filename = att["original_name"] or f"chat-{att['id'][:8]}.{att['ext']}"
    if not manual and not link and db.execute(
        "SELECT 1 FROM chat_attachments a JOIN chat_trip_archives ar ON ar.attachment_id=a.id "
        "WHERE a.user_id=? AND a.sha256=? AND a.original_name=? AND ar.project_id=? "
        "AND NOT EXISTS(SELECT 1 FROM trip_documents d WHERE d.id=ar.document_id) LIMIT 1",
        (uid, att["sha256"], att["original_name"], project_id),
    ).fetchone():
        # A client retry can allocate a new chat attachment ID for the same deleted original.
        existing = db.execute("SELECT * FROM trip_documents WHERE project_id=? AND uploader_user_id=? AND sha256=? "
                              "AND original_name=? ORDER BY (visibility='private') DESC,created_at,id LIMIT 1",
                              (project_id, uid, att["sha256"], filename)).fetchone()
        if not existing:
            return None
    if not existing and att["visibility"] is None:
        # Pre-preference attachments have no archive mapping. Preserve existing originals
        # (including the uploader’s later visibility changes) before materializing a new one.
        existing = db.execute(
            "SELECT * FROM trip_documents WHERE project_id=? AND uploader_user_id=? AND sha256=? "
            "AND original_name=? ORDER BY (visibility='private') DESC, created_at,id LIMIT 1",
            (project_id, uid, att["sha256"], filename),
        ).fetchone()
    if existing:
        ids = ([trip_item_id] if trip_item_id is not None else []) + list(trip_item_ids)
        doc = serialize_document(existing, linked_ids=links.append_items(db, project_id, existing["id"], ids))
    else:
        doc = save_vault_document(
            db, project_id=project_id, raw=raw, mime_type=att["mime_type"], ext=att["ext"],
            original_name=filename, title=Path(filename).stem, doc_kind=doc_kind or infer_doc_kind(filename, extracted),
            trip_item_id=trip_item_id, trip_item_ids=trip_item_ids, uploader_user_id=uid, uploader_name=uploader_name,
            extracted_text=extracted, visibility=visibility or att["visibility"],
        )
    db.execute("INSERT INTO chat_trip_archives(attachment_id,project_id,document_id) VALUES(?,?,?) "
               "ON CONFLICT(attachment_id,project_id) DO UPDATE SET document_id=excluded.document_id",
               (att["id"], project_id, doc["id"]))
    return doc


def _vault_document_path(doc_row) -> Path:
    rel = (doc_row["local_rel_path"] or "").strip()
    base = config.data_dir().resolve()
    target = (base / rel).resolve()
    if base not in target.parents or not target.is_file():
        raise FileNotFoundError("trip document file missing on disk")
    return target


def vault_document_available(doc_row) -> bool:
    """A database-only restore may lack file bytes. Avoid reading the entire file on a receipt check."""
    try:
        return _vault_document_path(doc_row).stat().st_size == doc_row["byte_size"]
    except (OSError, RuntimeError):
        return False


def read_vault_document_bytes(doc_row) -> tuple[bytes, Path]:
    target = _vault_document_path(doc_row)
    return target.read_bytes(), target


def delete_vault_file_on_disk(local_rel_path: str) -> None:
    rel = (local_rel_path or "").strip()
    if not rel:
        return
    base = config.data_dir().resolve()
    target = (base / rel).resolve()
    if base in target.parents and target.is_file():
        target.unlink(missing_ok=True)


def serialize_document(row, *, db=None, linked_ids=None, public_token: str = "") -> dict[str, Any]:
    doc_id = row["id"]
    pid = int(row["project_id"])
    if linked_ids is None:
        linked_ids = links.item_ids(db, pid, doc_id) if db is not None else ([row["trip_item_id"]] if row["trip_item_id"] else [])
    if public_token:
        download_url = f"/api/public/trip-coop/{public_token}/documents/{doc_id}/file"
    else:
        download_url = f"/api/trips/{pid}/documents/{doc_id}/file"
    keys = row.keys()
    return {
        "id": doc_id,
        "project_id": pid,
        "trip_item_id": linked_ids[0] if linked_ids else None,
        "trip_item_ids": linked_ids,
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


def vault_storage_stats(db, project_id: int, owner_uid: int, viewer_uid: int | None) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(config.data_dir())
        total_b, free_b = int(usage.total), int(usage.free)
    except OSError:
        total_b, free_b = 0, 0
    trip_row = db.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(SUM(byte_size), 0) AS bytes FROM trip_documents WHERE project_id=? "
        "AND (COALESCE(visibility,'shared')='shared' OR uploader_user_id=?)",
        (project_id, viewer_uid),
    ).fetchone()
    gdrive = get_gdrive_config_public(db, owner_uid)
    stats = {
        "server_total_bytes": total_b,
        "server_free_bytes": free_b,
        "trip_doc_count": int(trip_row["cnt"]),
        "trip_used_bytes": int(trip_row["bytes"]),
        "gdrive": {"configured": gdrive["configured"]},
    }
    if viewer_uid == owner_uid:
        stats["gdrive"] = gdrive
        stats["account_used_bytes"] = db.execute(
            "SELECT COALESCE(SUM(d.byte_size),0) FROM trip_documents d JOIN projects p ON p.id=d.project_id "
            "WHERE p.owner_id=? AND (COALESCE(d.visibility,'shared')='shared' OR d.uploader_user_id=?)",
            (owner_uid, owner_uid),
        ).fetchone()[0]
    return stats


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


def gdrive_config_version(row):
    # Exclude transfer status: another document syncing isn't a change of destination.
    if not row:
        return ""
    return trip_changes.version(row["auth_mode"], row["credentials_json"], row["folder_id"],
                                row["folder_name"], row["auto_sync"])


def sync_doc_to_gdrive(db, owner_uid: int, doc_row, *, expected_config_version=None) -> dict[str, Any]:
    cfg_row = db.execute("SELECT * FROM user_gdrive_configs WHERE user_id=?", (owner_uid,)).fetchone()
    if not cfg_row:
        raise RuntimeError("Google Drive not configured")
    if expected_config_version is not None and gdrive_config_version(cfg_row) != expected_config_version:
        raise RuntimeError("Google Drive configuration changed")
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
        # Token refresh can outlive both a visibility change and a destination
        # change. Check again immediately before sending the original.
        latest = db.execute(
            "SELECT visibility, gdrive_file_id FROM trip_documents WHERE id=? AND project_id=?",
            (doc_row["id"], doc_row["project_id"]),
        ).fetchone()
        target = db.execute("SELECT * FROM user_gdrive_configs WHERE user_id=?", (owner_uid,)).fetchone()
        if not latest or latest["visibility"] != "shared" or latest["gdrive_file_id"]:
            raise RuntimeError("Document no longer pending")
        if gdrive_config_version(target) != gdrive_config_version(cfg_row):
            raise RuntimeError("Google Drive configuration changed")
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
        if not updated:
            raise RuntimeError("Document no longer available")
        return serialize_document(updated, db=db)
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
        "version": trip_changes.version(dict(row)),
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


_FLIGHT_NUMBER = re.compile(r"(?<![A-Z0-9])([A-Z]{2}|[0-9][A-Z]|[A-Z][0-9])[ -]?(\d{1,4}[A-Z]?)(?![A-Z0-9])", re.I | re.ASCII)


def _flight_numbers(text):
    return {(airline + number).upper() for airline, number in _FLIGHT_NUMBER.findall(text)}


def _applied_trip_reply(reply, pid, item_ids):
    if reply["action_state"] == "undone":
        return False
    try:
        action = json.loads(reply["action_json"] or "{}")
        refs = json.loads(reply["applied_refs_json"] or "[]")
    except (ValueError, TypeError):
        return False
    for result in action.get("results", []) if isinstance(action, dict) else ():
        if not isinstance(result, dict) or result.get("status") != "applied":
            continue
        if ((result.get("type") == "create_trip" and result.get("id") == pid)
                or (result.get("type") == "create_trip_item" and result.get("id") in item_ids)):
            return True
    return reply["action_state"] == "applied" and isinstance(refs, list) and any(
        isinstance(ref, dict) and ref.get("table") == "trip_items" and ref.get("id") in item_ids for ref in refs
    )


def _attachment_still_present(row):
    # A hub refresh only stats the file. Preview/archival revalidates its bytes, size and digest.
    if not re.fullmatch(agent_brain.ATTACHMENT_ID_RE, row["id"]) or row["ext"] not in ALLOWED_VAULT_MIMES.values():
        return False
    try:
        with agent_brain._attachment_directory(row["user_id"]) as directory:
            info = os.stat(f"{row['id']}.{row['ext']}", dir_fd=directory, follow_symlinks=False)
            return stat.S_ISREG(info.st_mode) and info.st_size == row["byte_size"]
    except OSError:
        return False


def visible_chat_archive_source(db, uid, mode, before_message_id, text, attached, lead):
    rows = attached or db.execute(
        "WITH recent_messages AS (SELECT id,project_id,mode,sender_kind,speaker_slug FROM agent_messages "
        "WHERE user_id=? AND id<? ORDER BY id DESC LIMIT 60) "
        "SELECT a.* FROM recent_messages m JOIN chat_attachments a ON a.message_id=m.id AND a.user_id=? "
        "WHERE m.mode=? AND (m.mode!='direct' OR m.speaker_slug=?) AND m.sender_kind='user' AND (m.project_id IS NULL OR EXISTS "
        "(SELECT 1 FROM project_members pm WHERE pm.project_id=m.project_id AND pm.user_id=a.user_id)) "
        "ORDER BY m.id DESC,a.id",
        (uid, before_message_id, uid, mode, lead),
    ).fetchall()
    source = chat_vouchers.select_archive_source(text, rows, current=bool(attached))
    if source and source["purged_at"] is None and _attachment_still_present(source):
        return source
    return None


def recoverable_trip_attachments(db, pid, uid):
    """Suggest the signed-in editor's retained originals. Never open or share an attachment here."""
    if uid is None or not db.execute(
        "SELECT 1 FROM project_members WHERE project_id=? AND user_id=? AND role IN ('owner','editor')", (pid, uid),
    ).fetchone():
        return []
    rows = db.execute(
        "SELECT a.*,m.project_id,m.content_zh,m.content_en, "
        "(SELECT count(*) FROM chat_attachments b WHERE b.message_id=m.id AND b.user_id=a.user_id) AS attachment_count "
        "FROM chat_attachments a JOIN agent_messages m ON m.id=a.message_id AND m.user_id=a.user_id "
        "WHERE a.user_id=? AND a.purged_at IS NULL AND m.sender_kind='user' AND (m.project_id IS NULL OR EXISTS "
        "(SELECT 1 FROM project_members pm WHERE pm.project_id=m.project_id AND pm.user_id=a.user_id)) "
        "AND NOT EXISTS (SELECT 1 FROM trip_documents d WHERE d.project_id=? AND d.sha256=a.sha256 "
        "AND d.uploader_user_id=a.user_id) "
        "AND NOT EXISTS (SELECT 1 FROM chat_trip_archives ar JOIN chat_attachments prior ON prior.id=ar.attachment_id "
        "WHERE ar.project_id=? AND prior.user_id=a.user_id AND prior.sha256=a.sha256) "
        "AND NOT EXISTS (SELECT 1 FROM trash_items t WHERE t.entity_kind='trip_document' "
        "AND json_extract(t.payload_json,'$.trip_document.project_id')=? "
        "AND json_extract(t.payload_json,'$.trip_document.uploader_user_id')=a.user_id "
        "AND json_extract(t.payload_json,'$.trip_document.sha256')=a.sha256) "
        "ORDER BY a.created_at DESC,a.id LIMIT 200", (uid, pid, pid, pid),
    )
    items = db.execute("SELECT id,kind,code_badge,title_zh,title_en,meta_zh FROM trip_items WHERE project_id=?", (pid,)).fetchall()
    stays = {label.strip().casefold() for item in items if item["kind"] == "stay"
             for label in (item["title_zh"], item["title_en"]) if label and len(label.strip()) >= 4}
    item_ids = {r["id"] for r in items}
    flight_numbers = set()
    for item in items:
        if item["kind"] == "transit" and not trip_status.is_rail(item):
            flight_numbers.update(_flight_numbers(item["code_badge"]))
    matches, replies = {}, {}
    default_visibility = document_visibility(db, uid)
    for row in rows:
        mid = row["message_id"]
        if mid not in replies:
            replies[mid] = db.execute(
                "SELECT substr(content_zh,1,3000) AS content_zh,substr(content_en,1,3000) AS content_en, "
                "action_json,action_state,applied_refs_json FROM agent_messages WHERE user_id=? AND sender_kind='agent' "
                "AND id>? AND id<coalesce((SELECT min(id) FROM agent_messages WHERE user_id=? AND sender_kind='user' "
                "AND id>?),9223372036854775807) ORDER BY id LIMIT 4", (uid, mid, uid, mid),
            ).fetchall()
        turn = replies[mid]
        filename = row["original_name"]
        one = row["attachment_count"] == 1
        file_hint = bool(chat_vouchers.marker_kind(filename))
        user_text = row["content_zh"] + " " + row["content_en"]
        declared = bool(chat_vouchers.marker_kind(user_text))
        applied = any(_applied_trip_reply(reply, pid, item_ids) for reply in turn)
        if (applied and (one or file_hint)) or (row["project_id"] == pid and (file_hint or (one and declared))):
            match = "confirmed"
        else:
            text = " ".join([user_text, *(r["content_zh"] + " " + r["content_en"] for r in turn)])
            if not (one or file_hint):
                continue
            codes = _flight_numbers(text) & flight_numbers
            booking = chat_vouchers.marker_kind(text)
            # A previously discussed booking can be suggested even when the file had a camera-generated name.
            # An exact stay name or a single matching flight requires separate evidence that this was a booking.
            same_or_unassigned = row["project_id"] in (None, pid)
            named_stay = booking == "hotel" and any(name in text.casefold() for name in stays)
            same_trip_flight = row["project_id"] == pid and codes and booking == "flight"
            if len(codes) < 2 and not (same_or_unassigned and (named_stay or same_trip_flight)):
                continue
            match = "suggested"
        prior = matches.get(row["sha256"])
        if prior and (prior["match"] == "confirmed" or match == "suggested"):
            continue
        if _attachment_still_present(row):
            matches[row["sha256"]] = {
                "id": row["id"], "original_name": filename, "mime_type": row["mime_type"], "byte_size": row["byte_size"],
                "created_at": row["created_at"], "url": f"/api/chat/attachments/{row['id']}", "match": match,
                "visibility": row["visibility"] or default_visibility,
            }
    return sorted(matches.values(), key=lambda item: (item["match"] != "confirmed", -item["created_at"]))[:12]


# Bulk recovery is an explicit owner command. Other history questions only list candidates.
_HISTORY_SAVE = re.compile(
    r"(?:请|帮我|请帮我)?(?:把|将)我(?:之前|以前|历史|过去)(?:在)?(?:聊天|对话)(?:记录)?(?:中|里)?"
    r"(?:发给你|发过|上传过)?的(?:行程|出行)?(?:凭证|存根|附件)(?:都|全部)?(?:补到|存到|补入|归档到|放入|存入|加入)"
    r"(?:这趟|这次|本次|当前)行程(?:的存根|的网盘)?[。！!]?|"
    r"(?:please )?(?:recover|archive|save) my (?:previous|past) chat vouchers (?:for|to) this trip[.!]?", re.I,
)


def own_history_request(text):
    if _HISTORY_SAVE.fullmatch(text.strip()):
        return "save"
    owner = re.search(r"我的|我(?:之前|以前|在|跟|和|曾经|聊天)|my (?:old |previous |past )?chat", text, re.I)
    history = re.search(r"聊天|对话|之前发|以前发|之前传|以前传|chat", text, re.I)
    voucher = re.search(r"凭证|存根|机票|酒店|订单|附件|vouchers?|attachments?|tickets?|bookings?", text, re.I)
    lookup = re.search(r"找|查|看|列|漏|补|归档|存入|放入|加入|recover|list|find|archive|save|look for", text, re.I)
    if owner and history and voucher and lookup:
        return "list"
    return None


def recover_own_chat_vouchers(db, user, pid, mode):
    """List the uploader’s historical candidates without creating or sharing files."""
    rows = recoverable_trip_attachments(db, pid, user["id"])
    if not rows:
        return "你的聊天里没有找到可补入这趟行程的原件。", "I found no retained originals to recover for this trip in your chat.", []
    if mode == "list":
        return (f"存根页有 {len(rows)} 份历史原件可逐份核对和选择可见性。",
                f"Review {len(rows)} chat originals and choose sharing for each in the vault.", [])
    project = db.execute("SELECT name_zh,name_en FROM projects WHERE id=?", (pid,)).fetchone()
    offers = []
    for item in rows:
        if item["match"] != "confirmed":
            continue
        offers.append({
            "attachment_id": item["id"], "project_id": pid,
            "project_name": {"zh": project["name_zh"], "en": project["name_en"]},
            "original_name": item["original_name"], "doc_kind": chat_vouchers.marker_kind(item["original_name"]),
            "item_ids": [],
        })
    review = len(rows) - len(offers)
    zh = f"找到 {len(offers)} 份可找回的凭证，请逐份确认是否存入及可见性。" if offers else ""
    en = f"I found {len(offers)} originals. Confirm whether to save each one and who can see it." if offers else ""
    if review:
        zh += f"另有 {review} 份待核对的原件可在存根页查看。" if offers else f"存根页有 {review} 份历史原件可逐份核对和选择可见性。"
        en += f" Review {review} possible matches in the trip vault."
    return zh, en.strip(), offers

def build_trip_hub_state(db, project_row, *, viewer_is_owner: bool = False, viewer_uid: int | None = None) -> dict[str, Any]:
    pid = int(project_row["id"])
    owner_uid = int(project_row["owner_id"])
    ensure_coop_token(db, pid)
    refreshed = db.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
    linked_ids = links.by_document(db, pid, viewer_uid)
    docs = [
        serialize_document(r, linked_ids=linked_ids[r["id"]])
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
        "recoverable_attachments": recoverable_trip_attachments(db, pid, viewer_uid),
        "todos": todos,
        "memo": {
            "version": trip_changes.version(refreshed["trip_memo_md"] or ""),
            "body_md": refreshed["trip_memo_md"] if "trip_memo_md" in keys else "",
            "updated_by": refreshed["trip_memo_updated_by"] if "trip_memo_updated_by" in keys else "",
            "updated_at": int(refreshed["trip_memo_updated_at"] or 0) if "trip_memo_updated_at" in keys else 0,
        },
        "coop": coop_settings_dict(refreshed),
        "storage": vault_storage_stats(db, pid, owner_uid, viewer_uid),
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
    next_tok = secrets.token_urlsafe(16) if rotate_token or (cur["coop_enabled"] and enabled is False) else cur["coop_token"]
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
            "origin_tz": origin_tz,
            "dest_tz": dest_tz,
            "day_offset": int(r["day_offset"] or 0),
            "badge": r["code_badge"] or "",
            "title": {"zh": r["title_zh"], "en": r["title_en"]},
            "meta": {"zh": r["meta_zh"] or "", "en": r["meta_en"] or ""},
            "who": r["assignee"] or "",
            **({"transport_mode": "rail"} if r["kind"] == "transit" and trip_status.is_rail(r) else {}),
            "travelers": travel.parse_travelers_json(r["travelers_json"] if "travelers_json" in r.keys() else "[]"),
        }
        for r in items_rows
        for origin_tz, dest_tz in [trip_status.transit_zones(r) if r["kind"] == "transit"
                                   else (r["origin_tz"] or "", r["dest_tz"] or project_row["timezone"])]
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
    linked_ids = links.by_document(db, pid) if inc_vault else {}
    docs = (
        [
            serialize_document(r, public_token=token, linked_ids=linked_ids[r["id"]])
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
            "version": trip_changes.version(project_row["trip_memo_md"] or ""),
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
