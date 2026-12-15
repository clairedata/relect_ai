"""Deterministic pre-filtering before calling any LLM API (zero token cost)."""

import re
import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.privacy import is_fiche_label
from app.db.models import QCItem
from app.db.qex_parser import is_seed_question_name

# Standard CATI closed/non-substantive answers marked CLEAN automatically
KNOWN_STANDARD_CODES: frozenset[str] = frozenset(
    {
        "nsp",
        "ne sait pas",
        "je ne sait pas",
        "je ne sais pas",
        "sans opinion",
        "ras",
        "r.a.s",
        "rien",
        "rien a signaler",
        "rien à signaler",
        "aucun",
        "aucune",
        "aucun avis",
        "non",
        "oui",
        "s/o",
        "so",
        "sans objet",
        "nc",
        "neant",
        "néant",
        "pas d avis",
        "pas d'avis",
        "sans commentaire",
        "pas de commentaire",
    }
)

_TRAILING_PUNCT_RE = re.compile(r"^[\s\-_/\.\!\?]+|[\s\-_/\.\!\?]+$")
_ONLY_PUNCT_OR_SPACE_RE = re.compile(r"^[\s\-_/\.\,\;\:\!\?]*$")


def _normalize_code(text: str) -> str:
    stripped = _TRAILING_PUNCT_RE.sub("", text.strip().lower())
    # Collapse internal whitespace
    return re.sub(r"\s+", " ", stripped)


def is_empty_or_punctuation(text: str) -> bool:
    return bool(_ONLY_PUNCT_OR_SPACE_RE.match(text))


def is_known_standard_code(text: str) -> bool:
    normalized = _normalize_code(text)
    if normalized in KNOWN_STANDARD_CODES:
        return True
    # Also match accent-stripped form for robust comparison
    ascii_norm = "".join(
        ch for ch in unicodedata.normalize("NFKD", normalized) if not unicodedata.combining(ch)
    )
    return ascii_norm in KNOWN_STANDARD_CODES


def _autre_columns_of(item: QCItem, cache: dict[int, set[str]]) -> set[str]:
    from app.services.precoded import autre_columns

    if item.batch_id not in cache:
        cache[item.batch_id] = autre_columns(item.batch)
    return cache[item.batch_id]


def apply_deterministic_prefilter(
    session: Session, items: list[QCItem], use_hash_cache: bool = True
) -> tuple[list[QCItem], dict[str, int]]:
    """Apply zero-cost deterministic rules and human-validated hash-cache lookup.

    Returns:
        (remaining_for_ai, stats_dict)
    """
    stats = {
        "skipped_empty": 0,
        "skipped_personal_data": 0,
        "standard_code_clean": 0,
        "hash_cache_reused": 0,
        "queued_for_ai": 0,
    }
    autre_cache: dict[int, set[str]] = {}

    # Only reuse hash cache from human-validated (APPROVED/PUSHED) items so unreviewed
    # or mock-mode results never block a real LLM from analyzing new verbatims.
    cached_by_hash: dict[bytes, QCItem] = {}
    if use_hash_cache:
        candidate_hashes = {
            item.raw_hash for item in items if not is_empty_or_punctuation(item.raw_text)
        }
        if candidate_hashes:
            prev_rows = (
                session.execute(
                    select(QCItem)
                    .where(
                        QCItem.raw_hash.in_(candidate_hashes),
                        QCItem.ai_status.in_(("CLEAN", "ORTHO_FIX", "SEMANTIC_ANOMALY")),
                        QCItem.review_status.in_(("APPROVED", "PUSHED")),
                    )
                    .order_by(QCItem.item_id.desc())
                )
                .scalars()
                .all()
            )
            for prev in prev_rows:
                if prev.raw_hash not in cached_by_hash:
                    cached_by_hash[prev.raw_hash] = prev

    remaining_for_ai: list[QCItem] = []

    for item in items:
        if is_seed_question_name(item.question_shortcut, item.question_label):
            item.ai_status = "SKIPPED"
            item.ai_proposed_text = None
            item.ai_reason = "Identifiant SEED (non contrôlé)"
            item.ai_confidence = 1.0
            continue

        if is_fiche_label(item.question_label):
            item.ai_status = "SKIPPED"
            item.ai_proposed_text = None
            item.ai_reason = "Champ fiche (données personnelles, non envoyé à l'IA)"
            item.ai_confidence = 1.0
            stats["skipped_personal_data"] += 1
            continue

        if is_empty_or_punctuation(item.raw_text):
            item.ai_status = "SKIPPED"
            item.ai_proposed_text = item.raw_text
            item.ai_reason = "Chaîne vide ou ponctuation uniquement (pré-filtre)"
            item.ai_confidence = 1.0
            stats["skipped_empty"] += 1
            continue

        # Precoded answers are always checked against their coding: no shortcut
        # ("Autre, précisez" answers also carry their coding, but are plain open answers)
        precoded = item.precoded_codes is not None and (
            item.question_shortcut not in _autre_columns_of(item, autre_cache)
        )

        if not precoded and is_known_standard_code(item.raw_text):
            item.ai_status = "CLEAN"
            item.ai_proposed_text = item.raw_text
            item.ai_reason = "Code standard CATI reconnu (pré-filtre)"
            item.ai_confidence = 1.0
            stats["standard_code_clean"] += 1
            continue

        cached = cached_by_hash.get(item.raw_hash)
        if not precoded and cached is not None and cached.item_id != item.item_id:
            # If the cached item had a human-edited/approved fix, reuse that final text
            proposed = (
                cached.human_final_text
                if cached.review_status in ("APPROVED", "PUSHED")
                and cached.human_final_text is not None
                else cached.ai_proposed_text
            )
            item.ai_status = cached.ai_status
            item.ai_proposed_text = proposed if proposed is not None else item.raw_text
            item.ai_reason = (
                f"[Cache hash] {cached.ai_reason or 'Déjà analysé dans un lot précédent'}"[:500]
            )
            item.ai_confidence = cached.ai_confidence if cached.ai_confidence is not None else 0.98
            stats["hash_cache_reused"] += 1
            continue

        remaining_for_ai.append(item)
        stats["queued_for_ai"] += 1

    return remaining_for_ai, stats
