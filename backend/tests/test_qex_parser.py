"""Tests for the Askia binary ZippedQexFile CQuestion dictionary parser."""

import io
import struct
import zipfile

from app.db.qex_parser import parse_qex_questions


def _mfc_cstring(text: str) -> bytes:
    encoded = text.encode("utf-16-le")
    char_len = len(text)
    assert char_len < 0xFF
    return b"\xff\xfe\xff" + bytes([char_len]) + encoded


def test_parse_qex_questions_decodes_cquestion_entries():
    # Build a synthetic MFC CQuestion stream matching Askia's binary layout
    chunk0 = (
        b"\xf9\x01\x00\x00\x36\x00"
        + b"\xff\xff\x01\x00\x09\x00CQuestion"
        + struct.pack("<I", 701)
        + _mfc_cstring("relectt")
        + b"\x01\x00\x01\x00\x01\x00\x00\x00"
        + _mfc_cstring("Relecture")
    )
    chunk1 = (
        b"\x00\x00\x00\x00\x00\x01\x80"
        + struct.pack("<I", 681)
        + _mfc_cstring("Confirmation_du_nom")
        + b"\x01\x00\x02\x00\x04\x00\x00\x00"
        + _mfc_cstring("Pouvez-vous m'indiquer votre nom :")
    )
    chunk2 = (
        b"\x00\x00\x00\x00\x00\x01\x80"
        + struct.pack("<I", 689)
        + _mfc_cstring("SEED1")
        + b"\x01\x00\x02\x00\x04\x00\x01\x00"
        + _mfc_cstring("SEED1")
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("data", chunk0 + chunk1 + chunk2)

    parsed = parse_qex_questions(buf.getvalue())
    assert parsed[701].shortcut == "relectt"
    assert parsed[701].label == "Relecture"
    assert parsed[701].is_hidden is False

    assert parsed[681].shortcut == "Confirmation_du_nom"
    assert parsed[681].label == "Pouvez-vous m'indiquer votre nom :"
    assert parsed[681].is_hidden is False

    assert parsed[689].shortcut == "SEED1"
    assert parsed[689].is_hidden is True
