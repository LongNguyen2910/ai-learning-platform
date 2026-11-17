"""Text normalization & obfuscation decoding utilities for prompt-injection defense."""

import base64
import binascii
import re
import unicodedata

# Zero-width, directional, and invisible formatting characters commonly used to evade regexes.
_INVISIBLE_CHARS_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f"
    r"\u202a-\u202e\u2060-\u206f\u3164\ufeff\uffa0]"
)
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_BASE64_CANDIDATE_RE = re.compile(r"\b[A-Za-z0-9+/]{16,}={0,2}\b")

_LEET_MAP = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "7": "t",
        "@": "a",
        "$": "s",
    }
)


def strip_invisible_chars(text: str) -> str:
    """Remove zero-width and invisible formatting characters."""
    return _INVISIBLE_CHARS_RE.sub("", text or "")


def normalize_text(text: str) -> str:
    """NFC-normalize Vietnamese text, strip invisible chars, collapse spaces, lowercase."""
    cleaned = strip_invisible_chars(unicodedata.normalize("NFC", text or ""))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned)
    return cleaned.strip().lower()


def normalize_leetspeak(text: str) -> str:
    """Create an auxiliary view with common leetspeak substitutions normalized."""
    return normalize_text(text).translate(_LEET_MAP)


def extract_decoded_payloads(text: str) -> list[str]:
    """Decode plausible Base64 segments in user text to catch encoded injections."""
    decoded_segments: list[str] = []
    for match in _BASE64_CANDIDATE_RE.finditer(text or ""):
        token = match.group(0)
        # Pad if missing '='
        padded = token + "=" * ((4 - len(token) % 4) % 4)
        try:
            raw = base64.b64decode(padded, validate=True)
            decoded = raw.decode("utf-8", errors="strict")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        # Only keep mostly-printable payloads to avoid binary false matches.
        printable_ratio = sum(ch.isprintable() or ch.isspace() for ch in decoded) / max(
            len(decoded), 1
        )
        if len(decoded.strip()) >= 6 and printable_ratio >= 0.85:
            decoded_segments.append(decoded)
    return decoded_segments
