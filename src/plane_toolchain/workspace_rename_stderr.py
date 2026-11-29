"""The safe tail of a child's stderr for the workspace rename (shipped to the host).

Shared by the docker and snippet parts, so neither imports the other for it."""

import re


def stderr_tail(handle, limit=300, hide=()):
    """The last few lines of a child's stderr, safe to show: quoted text (names, roles, hosts
    and paths in quotes) and every name in `hide` (container names) is replaced, control
    characters are dropped and the result is capped.

    Best effort: a child could still name a value unquoted, which is why only a short tail is
    kept and nothing the tool read from the environment is ever added. An unquoted value cannot
    be told from ordinary words, so none is guessed at; the tail goes to the operator's own
    terminal only, never to a log, the journal, a receipt or Plane (PTC-115)."""
    handle.flush()
    handle.seek(0, 2)
    size = handle.tell()
    handle.seek(max(0, size - 4096))
    text = handle.read().decode("utf-8", "replace")
    lines = [line.strip() for line in text.splitlines() if line.strip()][-3:]
    text = " | ".join(lines)
    for name in sorted({h for h in hide if h}, key=len, reverse=True):
        text = re.sub(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", "<container>", text)
    text = re.sub(r"\"[^\"]*\"|'[^']*'", "<redacted>", text)
    return "".join(c for c in text if c.isprintable())[:limit]


SHIPPED = (stderr_tail,)
