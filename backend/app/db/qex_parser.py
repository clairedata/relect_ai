"""Parser for Askia .qex binary dictionary stored in [Cca].[dbo].[Surveys].[ZippedQexFile]."""

import io
import itertools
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


# Askia question types stored right after the shortcut in each CQuestion record
QEX_TYPE_CLOSED = 1
QEX_TYPE_OPEN = 4
QEX_TYPE_NUMERIC = 5


@dataclass(slots=True)
class QexQuestionMeta:
    question_id: int
    shortcut: str
    label: str
    is_hidden: bool = False
    # Position in the questionnaire file (= questionnaire order) and Askia type code
    position: int = 0
    qtype: int | None = None
    is_question: bool = True
    # Closed questions: maximum number of responses (1 = single choice)
    max_responses: int = 1


@dataclass(slots=True)
class QexModalities:
    captions: dict[int, str]  # response id (ClosedData value) -> caption
    by_question: dict[int, list[int]]  # QuestionID -> ordered response ids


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


def _record_shape(raw: bytes, record_pos: int, end_p: int) -> dict:
    """Flags after the shortcut: u16 is_question, u16 depth, u16 type, u16 hidden."""
    if end_p + 6 > len(raw):
        return {"position": record_pos}
    is_question = struct.unpack_from("<H", raw, end_p)[0] == 1
    qtype = struct.unpack_from("<H", raw, end_p + 4)[0]
    max_responses = 1
    if end_p + 34 <= len(raw):
        max_responses = max(1, min(struct.unpack_from("<I", raw, end_p + 30)[0], 1000))
    return {
        "position": record_pos,
        "qtype": qtype if is_question else None,
        "is_question": is_question,
        "max_responses": max_responses,
    }


def _unzip_qex(qex_blob: bytes) -> bytes:
    if not qex_blob:
        return b""
    try:
        with zipfile.ZipFile(io.BytesIO(qex_blob)) as zf:
            if "data" not in zf.namelist():
                return b""
            return zf.read("data")
    except zipfile.BadZipFile:
        return b""


def parse_qex_questions(qex_blob: bytes) -> dict[int, QexQuestionMeta]:
    """Decode QuestionID -> (shortcut, label, is_hidden) from Askia ZippedQexFile bytes."""
    raw = _unzip_qex(qex_blob)
    if not raw:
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
                    **_record_shape(raw, idx0, end_p),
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
                        **_record_shape(raw, idx, end_p),
                    )
        start = idx + 1

    return questions


_CSTRING = b"\xff\xfe\xff"
# CModalite record: [class tag] u32 id, 6 zero bytes, f64, u32, u32 language, CString caption
_MODALITY_HEADER = 26


def parse_qex_modalities(
    qex_blob: bytes, questions: dict[int, QexQuestionMeta] | None = None
) -> QexModalities:
    """Decode the response list (id -> caption) of closed questions from the .qex file."""
    raw = _unzip_qex(qex_blob)
    captions: dict[int, str] = {}
    positions: list[tuple[int, int]] = []
    if not raw:
        return QexModalities(captions={}, by_question={})
    i = raw.find(_CSTRING)
    while i != -1:
        s = i - _MODALITY_HEADER
        if (
            s >= 9
            and (raw[s - 1] == 0x80 or raw[s - 9 : s] == b"CModalite")
            and raw[s + 4 : s + 10] == b"\x00" * 6
        ):
            rid = struct.unpack_from("<I", raw, s)[0]
            res = _read_mfc_cstring(raw, i)
            if res and 0 < rid < 100_000_000 and rid not in captions:
                caption = " ".join(res[0].split())
                if caption:
                    captions[rid] = caption
                    positions.append((s, rid))
        i = raw.find(_CSTRING, i + 1)

    by_question: dict[int, list[int]] = {}
    if questions:
        # A response belongs to the last question record written before it
        ordered = sorted((q.position, q.question_id) for q in questions.values() if q.is_question)
        cursor = 0
        current: int | None = None
        for pos, rid in sorted(positions):
            while cursor < len(ordered) and ordered[cursor][0] < pos:
                current = ordered[cursor][1]
                cursor += 1
            if current is not None:
                by_question.setdefault(current, []).append(rid)
    return QexModalities(captions=captions, by_question=by_question)


_HTML_TAG_RE = re.compile(r"<[^>]+>")
_OPEN_SUFFIXES = ("_ouvert", "_open", "_o", "o")


def _norm_caption(label: str) -> str:
    return " ".join(_HTML_TAG_RE.sub(" ", label or "").split()).lower()


def _same_short_label(open_q: QexQuestionMeta, closed_q: QexQuestionMeta) -> bool:
    o = open_q.shortcut.strip().lower()
    c = closed_q.shortcut.strip().lower()
    if o == c or any(o == c + suffix for suffix in _OPEN_SUFFIXES):
        return True
    caption = _norm_caption(open_q.label)
    return bool(caption) and caption != o and caption == _norm_caption(closed_q.label)


def find_precoded_pairs(questions: dict[int, QexQuestionMeta]) -> dict[int, int]:
    """Precoded question = an open question immediately followed by a closed one sharing its
    short label (e.g. Q12o typed by the interviewer, then coded into Q12). Returns open -> closed."""
    ordered = sorted(
        (q for q in questions.values() if q.is_question and q.qtype is not None),
        key=lambda q: q.position,
    )
    pairs: dict[int, int] = {}
    for first, second in itertools.pairwise(ordered):
        if (
            first.qtype == QEX_TYPE_OPEN
            and second.qtype == QEX_TYPE_CLOSED
            and _same_short_label(first, second)
        ):
            pairs[first.question_id] = second.question_id
    return pairs


_AUTRE_SPLIT_RE = re.compile(r"[\s_\-.]*autres?(?:[\s_\-.].*)?$", re.IGNORECASE)


def _strip_accents(value: str) -> str:
    return "".join(
        ch for ch in unicodedata.normalize("NFKD", value) if not unicodedata.combining(ch)
    )


def find_autre_precisez_parents(questions: dict[int, QexQuestionMeta]) -> dict[int, int]:
    """'Autre, précisez' open question -> the closed question whose list it completes.

    Q6_Autres_précisez belongs to Q6 when a closed Q6 exists; otherwise to the closest closed
    question placed before it in the questionnaire. Returns open QuestionID -> closed QuestionID.
    """
    ordered = sorted(
        (q for q in questions.values() if q.is_question and q.qtype is not None),
        key=lambda q: q.position,
    )
    closed_by_shortcut = {
        q.shortcut.strip().lower(): q for q in ordered if q.qtype == QEX_TYPE_CLOSED
    }
    parents: dict[int, int] = {}
    last_closed: QexQuestionMeta | None = None
    for q in ordered:
        if q.qtype == QEX_TYPE_CLOSED:
            last_closed = q
            continue
        if q.qtype != QEX_TYPE_OPEN or not is_autre_precisez_name(q.shortcut, q.label):
            continue
        base = _AUTRE_SPLIT_RE.sub("", _strip_accents(q.shortcut.strip())).lower()
        parent = closed_by_shortcut.get(base) if base else None
        if parent is None:
            parent = last_closed
        if parent is not None:
            parents[q.question_id] = parent.question_id
    return parents
