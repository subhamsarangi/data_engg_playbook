"""HMAC request signing, shared by the client and the mock server.

String-to-sign:  METHOD \n PATH?QUERY \n TIMESTAMP \n SHA256(body)
Header sent:     X-Api-Key, X-Timestamp, X-Signature (hex HMAC-SHA256)
The server rejects stale timestamps (replay protection) and compares in constant time.
"""
from __future__ import annotations

import hashlib
import hmac

MAX_SKEW_SECONDS = 300


def body_sha256(body: bytes = b"") -> str:
    return hashlib.sha256(body).hexdigest()


def string_to_sign(method: str, path_and_query: str, timestamp: str, body: bytes = b"") -> str:
    return "\n".join([method.upper(), path_and_query, timestamp, body_sha256(body)])


def sign(secret: str, method: str, path_and_query: str, timestamp: str, body: bytes = b"") -> str:
    msg = string_to_sign(method, path_and_query, timestamp, body).encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def verify(secret, signature, method, path_and_query, timestamp, body=b"", now=None) -> bool:
    import time

    now = time.time() if now is None else now
    try:
        if abs(now - float(timestamp)) > MAX_SKEW_SECONDS:
            return False
    except ValueError:
        return False
    expected = sign(secret, method, path_and_query, timestamp, body)
    return hmac.compare_digest(expected, signature or "")
