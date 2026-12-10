"""Script STRICTEMENT EN LECTURE SEULE (SELECT uniquement) : décodage des questions du QEX Askia."""

import argparse
import io
import struct
import sys
import zipfile
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.db.session import create_configured_engine


def _read_mfc_cstring(buf: bytes, pos: int) -> tuple[str, int] | None:
    """Lire une CString UTF-16LE MFC (préfixe 0xFF 0xFE 0xFF + longueur)."""
    if pos + 4 > len(buf):
        return None
    if buf[pos : pos + 3] == b"\xff\xfe\xff":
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
        txt = buf[p : p + byte_len].decode("utf-16-le", errors="replace")
        return txt, p + byte_len
    return None


def parse_qex_questions(qex_blob: bytes) -> dict[int, dict]:
    """Extraire QuestionID -> Shortcut / méta depuis ZippedQexFile['data'] (format MFC CQuestion)."""
    with zipfile.ZipFile(io.BytesIO(qex_blob)) as zf:
        raw = zf.read("data")

    questions: dict[int, dict] = {}

    # 1er CQuestion au tout début du flux : ... "CQuestion" <qid:4> <shortcut:CString>
    marker0 = b"\xff\xff\x01\x00\x09\x00CQuestion"
    idx0 = raw.find(marker0)
    if idx0 != -1:
        p = idx0 + len(marker0)
        qid = struct.unpack_from("<I", raw, p)[0]
        res = _read_mfc_cstring(raw, p + 4)
        if res:
            shortcut, end_p = res
            questions[qid] = {"question_id": qid, "shortcut": shortcut, "offset": idx0, "after": raw[end_p : end_p + 16].hex(" ")}

    # Occurrences suivantes : balise MFC 0x8001 (\x01\x80) précédée de \x00\x00\x5c\x00...
    needle = b"\x00\x00\x00\x00\x00\x01\x80"
    start = 0
    while True:
        idx = raw.find(needle, start)
        if idx == -1:
            break
        p = idx + len(needle)
        if p + 8 <= len(raw):
            qid = struct.unpack_from("<I", raw, p)[0]
            res = _read_mfc_cstring(raw, p + 4)
            if res and 0 < qid < 100000:
                shortcut, end_p = res
                # Lire éventuelle 2e/3e CString dans les 120 octets suivants pour aperçu libellé
                labels: list[str] = []
                scan = end_p
                limit = min(len(raw), end_p + 180)
                while scan < limit and len(labels) < 2:
                    if raw[scan : scan + 3] == b"\xff\xfe\xff":
                        sres = _read_mfc_cstring(raw, scan)
                        if sres:
                            sval, scan = sres
                            if sval.strip():
                                labels.append(sval.strip())
                            continue
                    scan += 1
                questions[qid] = {
                    "question_id": qid,
                    "shortcut": shortcut,
                    "labels": labels,
                    "after": raw[end_p : end_p + 12].hex(" "),
                }
        start = idx + 1

    return questions


def main() -> int:
    parser = argparse.ArgumentParser(description="Décoder les QuestionID OpenData depuis le QEX")
    parser.add_argument("--survey-id", type=int, default=109)
    args = parser.parse_args()

    settings = get_settings()
    if not settings.askia_cca_dsn or not settings.askia_surveys_dsn:
        print("ERREUR : Renseignez ASKIA_CCA_DSN et ASKIA_SURVEYS_DSN dans .env.")
        return 1

    cca_engine = create_configured_engine(settings.askia_cca_dsn, readonly=True)
    surveys_engine = create_configured_engine(settings.askia_surveys_dsn, readonly=True)

    with cca_engine.connect() as conn:
        row = conn.execute(
            text("SELECT SurveyTitle, ZippedQexFile FROM dbo.Surveys WHERE SurveyID = :sid"),
            {"sid": args.survey_id},
        ).mappings().first()

    if not row or not row["ZippedQexFile"]:
        print("Étude ou ZippedQexFile introuvable.")
        return 1

    qdict = parse_qex_questions(bytes(row["ZippedQexFile"]))
    print(f"=== Étude {args.survey_id} ({row['SurveyTitle']}) : {len(qdict)} CQuestion décodée(s) ===")

    prefix = f"Askia{args.survey_id:04d}"
    with surveys_engine.connect() as conn:
        open_q = conn.execute(
            text(
                f"""
                SELECT d.QuestionID, COUNT(*) AS nb_rep
                FROM [dbo].[{prefix}Data] d
                INNER JOIN [dbo].[{prefix}Interview] i ON i.InterviewID = d.InterviewID
                WHERE i.Completed = 1 AND d.OpenData IS NOT NULL AND DATALENGTH(d.OpenData) > 0
                GROUP BY d.QuestionID
                ORDER BY d.QuestionID
                """
            )
        ).mappings().all()

    print(f"\n=== Mapping des {len(open_q)} QuestionID OpenData (Completed=1) ===")
    for item in open_q:
        qid = int(item["QuestionID"])
        meta = qdict.get(qid)
        if meta:
            print(
                f"  - QID={qid:<4} | rep={item['nb_rep']:<4} | Shortcut={meta['shortcut']!r} "
                f"| flags=[{meta['after']}] | labels={meta.get('labels', [])}"
            )
        else:
            print(f"  - QID={qid:<4} | rep={item['nb_rep']:<4} | NON TROUVÉ dans QEX")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
