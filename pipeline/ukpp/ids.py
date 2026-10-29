"""Deterministic identifiers shared by the pipeline and the hosted database.

series.id  = first 31 bits of sha1(code)   -> fits INT UNSIGNED, stable forever
project.id = first 63 bits of sha1(uid)    -> fits BIGINT UNSIGNED

Determinism means the PC and the server never need to exchange id mappings,
and a rebuilt local lake produces identical ids. Collisions are checked when
the registry is built (registry.check_collisions).
"""
import hashlib


def series_id(code: str) -> int:
    h = hashlib.sha1(code.strip().upper().encode("utf-8")).digest()
    return int.from_bytes(h[:4], "big") & 0x7FFFFFFF


def project_id(uid: str) -> int:
    h = hashlib.sha1(uid.strip().encode("utf-8")).digest()
    return int.from_bytes(h[:8], "big") & 0x7FFFFFFFFFFFFFFF
