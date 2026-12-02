"""Near-duplicate detection with SimHash (syndicated stories, re-posted headlines)."""

import hashlib
import re
from itertools import pairwise

_WORD = re.compile(r"[a-z0-9]+")
STOP = {
    "the",
    "a",
    "an",
    "of",
    "to",
    "in",
    "on",
    "for",
    "and",
    "or",
    "is",
    "are",
    "as",
    "at",
    "by",
    "with",
    "from",
    "its",
    "it",
    "be",
    "this",
    "that",
    "after",
    "says",
    "said",
}


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in STOP]


def simhash(text: str, bits: int = 64) -> int:
    """64-bit SimHash over word bigrams (signed, to fit Postgres BIGINT)."""
    toks = _tokens(text)
    feats = [" ".join(p) for p in pairwise(toks)] or toks or [text]
    v = [0] * bits
    for f in feats:
        h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
        for i in range(bits):
            v[i] += 1 if (h >> i) & 1 else -1
    out = 0
    for i in range(bits):
        if v[i] > 0:
            out |= 1 << i
    return out - (1 << 64) if out >= 1 << 63 else out


def distance(a: int, b: int) -> int:
    return bin((a ^ b) & ((1 << 64) - 1)).count("1")


def is_near_duplicate(a: int, b: int, threshold: int = 6) -> bool:
    return distance(a, b) <= threshold


_TAG = re.compile(r"\((?:NYSE|NASDAQ|Nasdaq|TSX|TSXV|NEO|AMEX|CBOE)\s*:\s*[A-Za-z.\-]+\)")
_NOISE = STOP | {
    "inc",
    "corp",
    "corporation",
    "ltd",
    "limited",
    "co",
    "plc",
    "nasdaq",
    "nyse",
    "tsx",
    "shares",
    "stock",
    "stocks",
}


def title_tokens(title: str) -> set[str]:
    return {w for w in _WORD.findall(_TAG.sub(" ", title).lower()) if w not in _NOISE}


def same_story(title_a: str, hash_a: int, title_b: str, hash_b: int) -> bool:
    """Near-duplicate if the SimHashes are close, or one headline's meaningful words are
    (almost) all contained in the other's (e.g. a syndicated copy with a tag added)."""
    if is_near_duplicate(hash_a, hash_b):
        return True
    a, b = title_tokens(title_a), title_tokens(title_b)
    small = min(len(a), len(b))
    return small >= 4 and len(a & b) / small >= 0.8
