"""Parser for Askia .qex binary dictionary stored in [Cca].[dbo].[Surveys].[ZippedQexFile]."""

import io
import re
import struct
import unicodedata
import zipfile
from dataclasses import dataclass

_SEED_TOKEN_RE = re.compile(r"(?:^|[^a-z0-9])seed\d*(?:[^a-z0-9]|$)", re.IGNORECASE)


def is_seed_question_name(shortcut: str, label: str = "") -> bool:
    """Return True when shortcut or label identifies an Askia SEED identifier column."""
    combined = f"{shortcut} {label}"
    return "[seed]" in label.lower() or bool(_SEED_TOKEN_RE.search(combined))


def is_autre_precisez_name(shortcut: str, label: str = "") -> bool:
    """Return True when shortcut or label corresponds to an 'Autres_précisez' / 'Autre, précisez' field."""
    combined = f"{shortcut} {label}".lower()
    ascii_text = "".join(
        ch for ch in unicodedata.normalize("NFKD", combined) if not unicodedata.combining(ch)
    )
    return "autre" in ascii_text and "precis" in ascii_text


@dataclass(slots=True)
class QexQuestionMeta:
    question_id: int
    shortcut: str
    label: str
    is_hidden: bool = False


def _read_mfc_cstring(buf: bytes, pos: int) -> tuple[str, int] | None:
    """Read an MFC serialized UTF-16LE CString prefixed by 0xFF 0xFE 0xFF."""
    if pos + 4 > len(buf) or buf[pos : pos + 3] != b"\xff\xfe\xff":
        return None
    p = pos + 3
    b0 = buf[p]
    p += 1
    if b0 < 0xFF:
        char_len = b0
    else:
        if p + 2 > len(buf):
            return None
        w = struct.unpack_from("<H", buf, p)[0]
        p += 2
        if w < 0xFFFF:
            char_len = w
        else:
            if p + 4 > len(buf):
                return None
            char_len = struct.unpack_from("<I", buf, p)[0]
            p += 4
    byte_len = char_len * 2
    if p + byte_len > len(buf):
        return None
    text = buf[p : p + byte_len].decode("utf-16-le", errors="replace")
    return text, p + byte_len


def _extract_caption_after(raw: bytes, start_pos: int, fallback: str) -> str:
    """Scan briefly after a CQuestion shortcut to capture the human-readable question caption."""
    scan = start_pos
    limit = min(len(raw), start_pos + 220)
    while scan < limit:
        if raw[scan : scan + 3] == b"\xff\xfe\xff":
            res = _read_mfc_cstring(raw, scan)
            if res:
                val, scan = res
                cleaned = " ".join(val.split())
                if cleaned:
                    return cleaned
                continue
        scan += 1
    return fallback


def parse_qex_questions(qex_blob: bytes) -> dict[int, QexQuestionMeta]:
    """Decode QuestionID -> (shortcut, label, is_hidden) from Askia ZippedQexFile bytes."""
    if not qex_blob:
        return {}
    try:
        with zipfile.ZipFile(io.BytesIO(qex_blob)) as zf:
            if "data" not in zf.namelist():
                return {}
            raw = zf.read("data")
    except zipfile.BadZipFile:
        return {}

    questions: dict[int, QexQuestionMeta] = {}

    # First CQuestion defines runtime class #1
    marker0 = b"\xff\xff\x01\x00\x09\x00CQuestion"
    idx0 = raw.find(marker0)
    if idx0 != -1:
        p = idx0 + len(marker0)
        if p + 4 <= len(raw):
            qid = struct.unpack_from("<I", raw, p)[0]
            res = _read_mfc_cstring(raw, p + 4)
            if res:
                shortcut, end_p = res
                is_hidden = end_p + 7 <= len(raw) and raw[end_p + 6] == 1
                label = _extract_caption_after(raw, end_p, shortcut)
                questions[qid] = QexQuestionMeta(
                    question_id=qid,
                    shortcut=shortcut,
                    label=label,
                    is_hidden=is_hidden,
                )

    # Subsequent CQuestion objects use MFC class back-reference 0x8001 (\x01\x80)
    needle = b"\x00\x00\x01\x80"
    start = 0
    while True:
        idx = raw.find(needle, start)
        if idx == -1:
            break
        p = idx + len(needle)
        if p + 8 <= len(raw):
            qid = struct.unpack_from("<I", raw, p)[0]
            res = _read_mfc_cstring(raw, p + 4)
            if res and 0 < qid < 1_000_000:
                shortcut, end_p = res
                if shortcut.strip():
                    is_hidden = end_p + 7 <= len(raw) and raw[end_p + 6] == 1
                    label = _extract_caption_after(raw, end_p, shortcut)
                    questions[qid] = QexQuestionMeta(
                        question_id=qid,
                        shortcut=shortcut,
                        label=label,
                        is_hidden=is_hidden,
                    )
        start = idx + 1

    return questions
