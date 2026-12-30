"""Text from outside the toolchain, made safe to show in a failure message.

A failure has to say why, but hosted and library error text can carry a key, a URL or a person's
address. This removes those, drops markup and bounds the length. Hosted text is also quoted and
labelled where it is shown, so a reader treats it as data.
"""

import re

LIMIT = 300
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_RULES = (
    (re.compile(r"<[^<>]{0,200}>"), " "),
    (re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.I), "[url]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    (re.compile(r"\b(bearer|basic)\s+[^\s,;\"']+", re.I), r"\1 [redacted]"),
    (
        re.compile(
            r"((?:x-)?api[_ -]?key|token|secret|password|passwd|authorization|cookie)"
            r"([\"']?\s*[:=]\s*[\"']?)(?!\[|bearer|basic)[^\s,;\"'}]+",
            re.I,
        ),
        r"\1\2[redacted]",
    ),
    (re.compile(r"plane_api_\w+"), "[redacted]"),
    # A long run with a digit in it is taken for a token. Object ids are kept.
    (
        re.compile(rf"(?<![\w+/=.-])(?!{_UUID}(?![\w-]))(?=[\w+/=.-]*\d)[\w+/=.-]{{24,}}"),
        "[redacted]",
    ),
)


def clean(text: str, secrets: tuple[str, ...] = ()) -> str:
    """One bounded line of `text` with the given secrets and anything secret-shaped removed."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text if len(text) <= LIMIT else text[: LIMIT - 1] + "…"
