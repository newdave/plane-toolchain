"""commit-msg hook: reject AI attribution trailers.

With `--conventional` it also requires a Conventional Commit title. CI uses that for the pull
request title and for the only commit of a single-commit pull request, because those become the
squash commit that release-please reads.
"""

import re
import sys

TOOLS = r"(?:claude|codex|chatgpt|openai|anthropic|copilot|cursor|gemini|aider|devin)"
# Optional suffix words (product/model names) after the tool name, e.g. "Claude Opus 4".
SUFFIX = (
    r"(?:\s+(?:code|cli|agent|ai|bot|opus|sonnet|haiku|fable|pro|flash|ultra|[\d.]+|\([^)]*\)))*"
)
# These names are never a person's, so any words may follow them. Claude, Gemini and Devin are also
# first names, so an unknown word after them counts only when a version number ends the name.
NEVER_PEOPLE = r"(?:codex|chatgpt|openai|anthropic|copilot|cursor|aider)"
AI_NAME = re.compile(
    rf"^(?:github\s+)?(?:{TOOLS}{SUFFIX}|{NEVER_PEOPLE}\s.*|{TOOLS}\s.*\s?v?\d+(?:\.\d+)*)$", re.I
)
AI_EMAIL = re.compile(
    r"@(?:[\w-]+\.)*(?:anthropic\.com|openai\.com|cursor\.com|cursoragent\.com)$"
    r"|^(?:\d+\+)?(?:copilot|cursor|claude|devin-ai-integration)[\w\[\]-]*@users\.noreply\.github\.com$",
    re.I,
)
TRAILER = re.compile(
    r"^\s*(?:co-authored|authored|co-developed|assisted|generated|created|written|made|suggested"
    r"|reviewed|tested|signed-off)-by:\s*(?P<name>.*?)\s*(?:<(?P<email>[^>]*)>)?\s*$",
    re.I,
)
CONVENTIONAL = re.compile(
    r"^(?:feat|fix|perf|refactor|docs|build|chore|ci|style|test|revert)(?:\([^()\s]+\))?!?: \S"
)
GENERATED = re.compile(rf"^[^\w]*generated\s+(?:with|by)\s+[^\w]*(?:github\s+)?{TOOLS}\b", re.I)


def is_ai_trailer(line):
    m = TRAILER.match(line)
    if not m:
        return False
    return bool(AI_NAME.match(m["name"]) or AI_EMAIL.search(m["email"] or ""))


def violations(message):
    lines = [ln for ln in message.splitlines() if not ln.startswith("#")]
    return [ln for ln in lines if is_ai_trailer(ln) or GENERATED.match(ln)]


def conventional_violation(message):
    """Return the first line when it is not a Conventional Commit title, else None.

    release-please skips any commit that does not parse, so a squash merge with such a title
    never reaches the changelog and cannot trigger a release.
    """
    lines = [ln for ln in message.splitlines() if not ln.startswith("#")]
    subject = lines[0].strip() if lines else ""
    return None if CONVENTIONAL.match(subject) else subject


def main(argv):
    conventional = "--conventional" in argv
    paths = [a for a in argv if a != "--conventional"]
    with open(paths[0], encoding="utf-8") as f:
        message = f.read()
    found = violations(message)
    for line in found:
        print(f"AI attribution not allowed: {line.strip()}", file=sys.stderr)
    bad_title = conventional_violation(message) if conventional else None
    if bad_title is not None:
        print(
            f"Not a Conventional Commit title: {bad_title!r}. Use a type prefix, for example "
            "'fix(cli): surface 403 errors' or 'feat: add the update command'. release-please "
            "skips other titles, so the change would be missing from the release notes.",
            file=sys.stderr,
        )
    return 1 if found or bad_title is not None else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
