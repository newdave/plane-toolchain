"""A stateful fake `gh` for variable and secret commands; it logs argv and stdin.

install(directory, state) writes an executable `gh` into directory. The fake keeps its
variables, secret names and secret update times in state/vars.json and appends one JSON line per call to
state/calls.jsonl, so tests can assert on what was passed and on which stream.
"""

import sys

PROGRAM = """#!{python}
import json, os, sys
from pathlib import Path

state = Path({state!r})
args = sys.argv[1:]
data = None if sys.stdin.isatty() else sys.stdin.read()
with open(state / "calls.jsonl", "a") as log:
    log.write(json.dumps({{"argv": args, "stdin": data, "env_has_key": "PLANE_API_KEY" in os.environ}}) + "\\n")
store = state / "vars.json"
db = json.loads(store.read_text()) if store.exists() else {{"variables": {{}}, "secrets": []}}
kind, action = args[0], args[1]
name = args[2] if len(args) > 2 and not args[2].startswith("-") else None
if "{fail}" in args:
    sys.exit(1)
if kind == "variable" and action == "list":
    print(json.dumps([{{"name": k, "value": v}} for k, v in db["variables"].items()]))
elif kind == "secret" and action == "list":
    print(json.dumps([{{"name": k, "updatedAt": db.get("secret_times", {{}}).get(k, "T0")}} for k in db["secrets"]]))
elif kind == "variable" and action == "set":
    db["variables"][name] = data
elif kind == "variable" and action == "delete":
    db["variables"].pop(name)
elif kind == "secret" and action == "set":
    db["secrets"] = sorted(set(db["secrets"]) | {{name}})
    db["secret_value_len"] = len(data)
    db["clock"] = db.get("clock", 0) + 1
    db.setdefault("secret_times", {{}})[name] = "T%d" % db["clock"]
elif kind == "secret" and action == "delete":
    db["secrets"].remove(name)
else:
    sys.exit(2)
store.write_text(json.dumps(db))
"""


def install(directory, state, fail=""):
    """Write the fake gh; `fail` is an argv word that makes any call containing it exit 1."""
    directory.mkdir(parents=True, exist_ok=True)
    state.mkdir(parents=True, exist_ok=True)
    program = directory / "gh"
    program.write_text(
        PROGRAM.format(python=sys.executable, state=str(state), fail=fail or "__never__")
    )
    program.chmod(0o755)
