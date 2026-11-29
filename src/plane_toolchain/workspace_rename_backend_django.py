"""Django binding of the workspace rename snippet, run through `manage.py shell` in the API
container: the operation table, the ORM and Live bindings and the request transport.

Emits one JSON line per event through `emit` and writes nothing to disk. Events carry only ids,
tables, columns and counts, with one exception: `journal` events carry the original values of a
row about to be written, because the host must persist them (T5's `append_journal`, mode 0600)
for a byte-exact revert. The host never prints them. This part ships last; see
`workspace_rename.SNIPPET_PARTS` for the order.
"""

# Dependencies below exist in the Plane backend image, not in this project's environment.
# pyright: reportMissingImports=false, reportUndefinedVariable=false
# ruff: noqa: F821

import json
import sys

if "validate_slug" not in globals():  # absent only when imported outside the shipped snippet
    from plane_toolchain.workspace_rename_backend_check import (  # noqa: F401
        check,
        slugs,
    )
    from plane_toolchain.workspace_rename_backend_apply import (  # noqa: F401
        step_rows,
        step_slug,
    )
    from plane_toolchain.workspace_rename_backend_restore import (  # noqa: F401
        _Refuse,
        flush_cache,
        health,
        restore,
    )


class JournalNotAcked(RuntimeError):
    """The host did not acknowledge a journal line (stdin ended or held something else)."""


def _read_ack():
    """Block until the host acknowledges the journal line just printed.

    The host writes `ack` on stdin only after the line is fsynced in its journal. Anything else,
    end of input included (the host was killed), raises, so the row the line covers is never
    written: step_slug rolls back, step_rows stops before the row."""
    if sys.stdin.buffer.readline() != b"ack\n":
        raise JournalNotAcked("journal line not acknowledged")


def _stdin_journal(stdin, expected):
    """Yield the journal records the host streams after the program: one JSON object per line,
    ended by an empty line. Input that ends first (the host was killed mid-stream), a line that
    is not JSON, or a record count other than `expected` (the host's own count) refuses the
    journal; `restore` has written nothing by then."""
    count = 0
    while True:
        raw = stdin.readline()
        if raw == b"\n":
            break
        try:
            record = json.loads(raw)
        except ValueError:  # includes the empty read at end of input
            raise _Refuse("journal_invalid") from None
        count += 1
        yield record
    if type(expected) is not int or count != expected:  # a bool or text is no count
        raise _Refuse("journal_invalid")


OPERATIONS = {
    "check": check,
    "slugs": slugs,
    "step_slug": step_slug,
    "step_rows": step_rows,
    "restore": restore,
    "health": health,
    "flush_cache": flush_cache,
}


def run(op, args, orm, emit, convert, probe=None):
    """Run one operation and return its success. `convert(html, variant)` serves step_rows;
    `probe()` (the API status) serves health. No other operation receives either."""
    if op not in OPERATIONS:
        emit({"event": "error", "reason": "unknown_op"})
        return False
    if op == "health":
        return health(args, orm, emit, probe=probe)
    if op == "step_rows":
        return step_rows(args, orm, emit, convert)
    return OPERATIONS[op](args, orm, emit)


API_URL = "http://127.0.0.1:8000"  # ASSUMPTION: the API serves on port 8000 in its container


def _api_probe(args):
    """Return a probe for the API's /api/instances/ status. The payload `api_url` wins over
    API_URL; the URL is never emitted. Raises on connection errors and after a 10 s timeout.
    Redirects are not followed, so a redirect's 3xx status fails the health check."""
    endpoint = (args.get("api_url") or API_URL).rstrip("/") + "/api/instances/"

    def probe():
        import requests

        return requests.get(endpoint, timeout=10, allow_redirects=False).status_code

    return probe


def _live_convert(args):
    """Live /live/convert-document/ client, or None when no URL is configured.

    The payload `live_url` wins, else the API container's CE_PLANE_LIVE_URL (as pages_backend).
    The URL is never emitted. Raises on HTTP errors and after a 20 s timeout."""
    import os

    base = args.get("live_url") or os.environ.get("CE_PLANE_LIVE_URL")
    if not base:
        return None
    endpoint = base.rstrip("/") + "/live/convert-document/"

    def convert(html, variant):
        import requests

        response = requests.post(
            endpoint, json={"description_html": html, "variant": variant}, timeout=20
        )
        response.raise_for_status()
        return response.json()

    return convert


def _django_orm():
    """Bind the real Plane models; only called inside the API container."""
    from django.apps import apps
    from django.conf import settings
    from django.core.exceptions import FieldDoesNotExist
    from django.core.cache import cache
    from django.db import connection
    from django.db import models as dj
    from django.db import transaction
    from plane.db.models import (
        Description,
        EmailNotificationLog,
        Issue,
        IssueComment,
        Notification,
        Page,
        Workspace,
    )
    from plane.utils.constants import RESTRICTED_WORKSPACE_SLUGS

    class Unfiltered:  # soft-delete managers hide deleted rows; fall back to the base manager
        def __init__(self, model):
            self.all_objects = getattr(model, "all_objects", model._base_manager)

    class Orm:
        pass

    orm = Orm()
    models = {
        "workspace": Workspace,
        "issue": Issue,
        "page": Page,
        "comment": IssueComment,
        "notification": Notification,
        "description": Description,
        "email_log": EmailNotificationLog,
    }
    orm.models = {key: Unfiltered(model) for key, model in models.items()}
    orm.settings, orm.restricted_slugs = settings, set(RESTRICTED_WORKSPACE_SLUGS)
    orm.atomic, orm.cache = transaction.atomic, cache

    def text_columns():
        for model in apps.get_models():
            for field in model._meta.concrete_fields:
                if isinstance(field, dj.JSONField):
                    kind = "json"
                elif isinstance(field, (dj.TextField, dj.CharField)):
                    kind = "text"
                else:
                    continue
                yield model._meta.db_table, Unfiltered(model), field.attname, field.column, kind

    orm.text_columns = lambda: list(text_columns())

    def describe(key, name):
        """{"kind", "db_type"} of a model field by name or attname, or None when it is absent."""
        try:
            field = models[key]._meta.get_field(name)
        except FieldDoesNotExist:
            return None
        kinds = (
            ("json", dj.JSONField),
            ("binary", dj.BinaryField),
            ("text", (dj.TextField, dj.CharField)),
        )
        kind = next((label for label, cls in kinds if isinstance(field, cls)), "other")
        return {"kind": kind, "db_type": field.db_type(connection)}

    orm.describe = describe
    orm.table_name = lambda key: models[key]._meta.db_table
    return orm


def _main(
    request, orm_factory, convert_factory, out, probe_factory=None, ack=_read_ack, stdin=None
):
    """Run one request, writing each event as one sorted-key JSON line through `out`. After a
    `journal` line, `ack()` must return before the operation goes on (and writes the row).

    The request carries everything an operation needs except restore's journal: stdin carries
    the request and program first (see the host's BOOTSTRAP), then that journal when the
    request says `journal_stream` (`stdin` defaults to sys.stdin.buffer), then only acks."""
    args = request["args"]
    if args.get("journal_stream") is True:
        args = {
            **args,
            "journal": _stdin_journal(stdin or sys.stdin.buffer, args.get("journal_records")),
        }

    def emit(event):
        out(json.dumps(event, sort_keys=True))
        if event.get("event") == "journal":
            ack()

    run(
        request["op"],
        args,
        orm_factory(),
        emit,
        convert_factory(args),
        probe_factory(args) if probe_factory else None,
    )


# The tail's exit status is always 0: the host must read the final `summary` event's `ok`.
if "RENAME_REQUEST" in globals():  # the host prepends this only when piping to manage.py shell
    _main(
        RENAME_REQUEST,
        _django_orm,
        _live_convert,
        lambda line: print(line, flush=True),
        _api_probe,
    )
