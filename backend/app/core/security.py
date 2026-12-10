"""Cryptographic hash and SQL identifier safety helpers."""

import hashlib
import re

# Strict whitelist for dynamic SQL Server table/column identifiers coming from INFORMATION_SCHEMA
_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_]+$")


def compute_askia_text_hash(text: str | None) -> bytes:
    """Compute SHA-256 over UTF-16LE bytes (no BOM) to match SQL Server NVARCHAR HASHBYTES.

    In Microsoft SQL Server:
        HASHBYTES('SHA2_256', CAST(ISNULL([col], N'') AS NVARCHAR(MAX)))
    hashes the UTF-16 Little-Endian byte representation of the string.
    """
    normalized = text or ""
    return hashlib.sha256(normalized.encode("utf-16-le")).digest()


def hash_to_hex(digest: bytes) -> str:
    return digest.hex()


def validate_sql_identifier(identifier: str) -> str:
    """Validate that a dynamic SQL table or column name contains only safe identifier characters."""
    if not identifier or not _SQL_IDENTIFIER_RE.match(identifier):
        raise ValueError(f"Unsafe SQL identifier rejected: {identifier!r}")
    return identifier


def enforce_truncation_guard(text: str, max_length: int) -> tuple[str, bool]:
    """Ensure text respects Askia column max_length (0 or <=0 means NVARCHAR(MAX)/NTEXT)."""
    if max_length > 0 and len(text) > max_length:
        return text[:max_length], True
    return text, False
