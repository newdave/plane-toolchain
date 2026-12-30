"""Text from outside the toolchain, made safe to show in a failure message.

A failure has to say why, but hosted and library error text can carry a key, a URL or a person's
address. This removes those, drops markup and bounds the length. Hosted text is also quoted and
labelled where it is shown, so a reader treats it as data.
"""

import re

LIMIT = 300
_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
# A key's name with its separator, including the backslash-escaped form inside a JSON string.
_KEY = r"(?:(?:x-)?api[_ -]?key|token|secret|password|passwd)(?:\\*[\"'])?\s*[:=]\s*"
_RULES = (
    (re.compile(r"<[^<>]{0,200}>"), " "),
    (re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.I), "[url]"),
    (re.compile(r"(?<![\w:/])//(?=[\w-]+[.:/])\S+"), "[url]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "[email]"),
    # A header's value goes to the end of its line, so no later part of it is left behind.
    (
        re.compile(
            r"\b((?:set-)?cookie|(?:proxy-)?authorization)((?:\\*[\"'])?\s*[:=]\s*)[^\r\n]+", re.I
        ),
        r"\1\2[redacted]",
    ),
    # A quoted value goes to its closing quote, or to the end of the line when it has none.
    (re.compile(rf"({_KEY})(\\+[\"']).*?(\\+[\"']|$)", re.I | re.M), r"\1\2[redacted]\3"),
    (
        re.compile(rf"({_KEY})([\"'])(?:\\.|(?!\2)[^\\\r\n])*(\2|\\?$)", re.I | re.M),
        r"\1\2[redacted]\3",
    ),
    (re.compile(r"\b(bearer|basic)\s+[^\s,;\"']+", re.I), r"\1 [redacted]"),
    (re.compile(rf"({_KEY})(?![\\\"'\[]|bearer|basic)[^\s,;\"'}}]+", re.I), r"\1[redacted]"),
    # An international number; only the "+" form, so that ids and dates are kept.
    (re.compile(r"(?<![\w+:])\+\d(?:[ ().-]?\d){6,14}(?!\d)"), "[phone]"),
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
