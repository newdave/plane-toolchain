"""Apply operations of the workspace rename snippet: `step_slug` (one transaction) and
`step_rows` (one row at a time).

Each emits the journal line for a row before it writes that row, with queryset `.update()`
only. Under the shipped tail, emitting a journal line returns only once the host has
acknowledged it on stdin (after its fsync); no acknowledgement, no write.

`APPLY_OPS` lives here and the host's snippet part imports it, so the op names are set once.
"""

# Dependencies below exist in the Plane backend image, not in this project's environment.
# pyright: reportMissingImports=false, reportUndefinedVariable=false
# ruff: noqa: F821

import base64

if "validate_slug" not in globals():  # absent only when imported outside the shipped snippet
    from plane_toolchain.workspace_rename_match import (  # noqa: F401
        hosts_from_url,
        rewrite_html,
    )

    # Imported by name, so each part holds its own PROGRESS_EVERY; tests patch it in every part.
    from plane_toolchain.workspace_rename_backend_scope import (  # noqa: F401
        BINARY_COLUMNS,
        PAGE_SIZE,
        PROGRESS_EVERY,
        ROW_FIELDS,
        ROW_STEP,
        SLUG_STEP,
        STALE_BINARY,
        UNOWNED,
        _live_slugs,
        _owned,
        _rewrite,
        _scope,
        _stale,
        _workspace_id,
    )


# The operations that emit journal events; the host reads these names to tell which runs
# may carry a `record`.
APPLY_OPS = ("step_slug", "step_rows")


class _Abort(Exception):
    """Stop a step with a content-free reason; rolls back an enclosing transaction."""

    def __init__(self, reason, **where):
        super().__init__(reason)
        self.event = {"event": "error", "reason": reason, **where}


class JournalValueError(TypeError):
    """A binary column read back as something other than bytes; it cannot be journalled."""


def _journal_value(column, value):
    """JSON-safe original: binary columns as base64 text (memoryview and bytes alike)."""
    if column in BINARY_COLUMNS and value is not None:
        if not isinstance(value, (bytes, bytearray, memoryview)):
            raise JournalValueError(column)
        return base64.b64encode(bytes(value)).decode("ascii")
    return value


def journal_values(record):
    """Column values of a journal row record, binary columns decoded back to bytes."""
    return {
        column: base64.b64decode(value, validate=True)
        if column in BINARY_COLUMNS and value is not None
        else value
        for column, value in record["fields"].items()
    }


def _emit_row(emit, table, row_id, originals):
    record = {
        "kind": "row",
        "table": table,
        "id": row_id,
        "fields": {c: _journal_value(c, v) for c, v in originals.items()},
    }
    emit({"event": "journal", "record": record})


def _pages(manager, lookup, columns, emit):
    """Yield rows in pk order, PAGE_SIZE per query (keyset paging); never load a whole table.

    Emits a `progress` event every PROGRESS_EVERY rows, so a long scan over unchanged rows keeps
    re-arming the host's deadline."""
    last = None
    scanned = 0
    while True:
        query = manager.filter(**lookup)
        if last is not None:
            query = query.filter(pk__gt=last)
        page = list(query.order_by("pk").values("pk", *columns)[:PAGE_SIZE])
        for row in page:
            scanned += 1
            if scanned % PROGRESS_EVERY == 0:
                emit({"event": "progress"})
            yield row
        if len(page) < PAGE_SIZE:
            return
        last = page[-1]["pk"]


def _renamed_refusal(orm, old, new, workspace_id):
    """Refusal reason unless OLD is gone and NEW is held by exactly `workspace_id`, else None.

    `workspace_id` is the id step_slug renamed, from the journal's workspace record. Without
    it, a NEW workspace that this rename never touched would look like a finished slug step.
    """
    if not workspace_id:
        return "workspace_id_missing"
    current = _live_slugs(orm, new)
    if _live_slugs(orm, old) or not current:
        return "slug_not_renamed"
    if current != [str(workspace_id)]:
        return "workspace_mismatch"
    return None


def step_slug(args, orm, emit):
    """One transaction: the workspace slug, then comments, their Description mirrors and
    notification data. Each original is journalled before its row is written, and each write
    is guarded on those originals; any error rolls everything back. Never calls Live.

    The summary carries the renamed `workspace_id`. Re-running after a commit is a no-op only
    when args name that same id (`workspace_id`) and NEW is held by it."""
    old, new = args["old"], args["new"]
    given = args.get("workspace_id")
    summary = {"event": "summary", "ok": False, "step": "slug"}
    if given and not _live_slugs(orm, old):
        reason = _renamed_refusal(orm, old, new, given)
        if reason:
            emit({"event": "refuse", "reason": reason})
            emit(summary)
            return False
        emit({**summary, "ok": True, "already": True, "workspace_id": str(given)})
        return True
    workspace_id = _workspace_id(orm, old, new, emit)
    if workspace_id is None:
        emit(summary)
        return False
    if given and str(given) != workspace_id:
        emit({"event": "refuse", "reason": "workspace_mismatch"})
        emit(summary)
        return False
    hosts = hosts_from_url(orm.settings.WEB_URL)
    rewritten = not_rebuilt = 0
    try:
        with orm.atomic():
            emit(
                {
                    "event": "journal",
                    "record": {"kind": "workspace", "id": workspace_id, "slug": old},
                }
            )
            workspaces = orm.models["workspace"].all_objects
            if workspaces.filter(pk=workspace_id, slug=old).update(slug=new) != 1:
                raise _Abort("slug_update_failed")
            for table, key, columns in SLUG_STEP:
                manager = orm.models[key].all_objects
                names = [c for c, _ in columns]
                owner = () if key in UNOWNED else ("workspace_id",)
                extra = (STALE_BINARY[2],) if table == STALE_BINARY[0] else ()
                for row in _pages(
                    manager, _scope(key, workspace_id), (*owner, *names, *extra), emit
                ):
                    if not _owned(key, row, workspace_id, old):
                        continue
                    changes = {}
                    for column, kind in columns:
                        value, n = _rewrite(row[column], kind, old, new, hosts)
                        if n:
                            changes[column] = value
                    if not changes:
                        continue
                    row_id = str(row["pk"])
                    originals = {c: row[c] for c in changes}
                    _emit_row(emit, table, row_id, originals)
                    # Guarded on the journalled originals: a concurrent edit aborts the step.
                    if manager.filter(pk=row["pk"], **originals).update(**changes) != 1:
                        raise _Abort("row_changed", table=table, id=row_id)
                    rewritten += 1
                    # The stored binary is left as is (no Live call here); check gates it.
                    not_rebuilt += _stale(table, row)
    except _Abort as stop:
        emit(stop.event)
        emit(summary)
        return False
    except Exception as exc:  # rolled back by atomic(); report the type only, never content
        emit({"event": "error", "reason": "write_failed", "detail": type(exc).__name__})
        emit(summary)
        return False
    emit(
        {
            **summary,
            "ok": True,
            "rewritten": rewritten,
            "not_rebuilt": not_rebuilt,
            "workspace_id": workspace_id,
        }
    )
    return True


def _rebuilt(result, html, stripped, old, new, hosts):
    """Validate a Live answer into the four columns to write; raise ValueError if unusable."""
    if (
        not isinstance(result, dict)
        or not isinstance(result.get("description_json"), dict)
        or not isinstance(result.get("description_binary"), str)
        or not result["description_binary"]
    ):
        raise ValueError("unusable conversion")
    binary = base64.b64decode(result["description_binary"], validate=True)
    if isinstance(result.get("description_stripped"), str):
        stripped = result["description_stripped"]
    elif isinstance(stripped, str):  # Live omits it: rewrite the stored text instead
        stripped = rewrite_html(stripped, old, new, hosts)[0]
    return {
        "description_html": html,
        "description_json": result["description_json"],
        "description_binary": binary,
        "description_stripped": stripped,
    }


def step_rows(args, orm, emit, convert=None):
    """Rewrite work item and Page descriptions that still match OLD, one row at a time.

    The HTML is rewrite_html(original); the editor fields come from Live (`rich` for work
    items, `document` for Pages). Order per row: convert, journal, update. The journal holds
    the row as the page query read it (every ROW_FIELDS column, one read), and the update is
    guarded on that read's HTML. A failed conversion stops the step before that row is touched.
    Resume re-derives the remaining rows, because a written row no longer matches."""
    old, new = args["old"], args["new"]
    summary = {"event": "summary", "ok": False, "step": "rows"}
    workspace_id = args.get("workspace_id")
    reason = _renamed_refusal(orm, old, new, workspace_id)
    if reason is None and convert is None:
        reason = "live_url_missing"
    if reason:
        emit({"event": "refuse", "reason": reason})
        emit(summary)
        return False
    workspace_id, hosts, rewritten = str(workspace_id), hosts_from_url(orm.settings.WEB_URL), 0
    where = {}
    try:
        for table, key, variant in ROW_STEP:
            manager = orm.models[key].all_objects
            for row in _pages(manager, {"workspace_id": workspace_id}, ROW_FIELDS, emit):
                where = {}
                html = row["description_html"]
                if not isinstance(html, str):
                    continue
                new_html, n = rewrite_html(html, old, new, hosts)
                if not n:
                    continue
                row_id = str(row["pk"])
                where = {"table": table, "id": row_id}
                original = {c: row[c] for c in ROW_FIELDS}
                try:
                    fields = _rebuilt(
                        convert(new_html, variant),
                        new_html,
                        original["description_stripped"],
                        old,
                        new,
                        hosts,
                    )
                except Exception:  # Live down, timeout or bad answer: write nothing here
                    emit({"event": "error", "reason": "convert_failed", **where})
                    emit({**summary, "rewritten": rewritten})
                    return False
                _emit_row(emit, table, row_id, original)
                # The HTML guard makes the write a no-op if the row changed since it was read.
                if manager.filter(pk=row["pk"], description_html=html).update(**fields) != 1:
                    emit({"event": "error", "reason": "row_changed", **where})
                    emit({**summary, "rewritten": rewritten})
                    return False
                rewritten += 1
    except Exception as exc:  # report the type only, never content; earlier rows stay written
        reason = "row_failed" if where else "read_failed"
        emit({"event": "error", "reason": reason, **where, "detail": type(exc).__name__})
        emit({**summary, "rewritten": rewritten})
        return False
    emit({**summary, "ok": True, "rewritten": rewritten})
    return True
