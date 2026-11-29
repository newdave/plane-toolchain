"""Restore, health and cache flush operations of the workspace rename snippet.

`restore` writes the journal (streamed on stdin after the program) back in one transaction and
never calls Live. `health` is read-only; `flush_cache` clears the cache.
"""

# Dependencies below exist in the Plane backend image, not in this project's environment.
# pyright: reportMissingImports=false, reportUndefinedVariable=false
# ruff: noqa: F821

if "validate_slug" not in globals():  # absent only when imported outside the shipped snippet
    from plane_toolchain.workspace_rename_match import (  # noqa: F401
        hosts_from_url,
    )
    from plane_toolchain.workspace_rename_backend_scope import (  # noqa: F401
        ROW_FIELDS,
        ROW_STEP,
        SLUG_STEP,
        UNOWNED,
        _live_slugs,
        _rewrite,
    )
    from plane_toolchain.workspace_rename_backend_apply import (  # noqa: F401
        _Abort,
        journal_values,
    )


# Restore knows each journalled table's model key and the columns it may write back. Columns
# with a kind are re-derived (the expected rewritten value) and guard the write; work items and
# Pages guard on description_html only, because Live built their editor fields.
RESTORE_COLUMNS = {
    **{table: (key, dict(columns)) for table, key, columns in SLUG_STEP},
    **{
        table: (key, {c: "html" if c == "description_html" else None for c in ROW_FIELDS})
        for table, key, _ in ROW_STEP
    },
}


ROW_TABLES = tuple(table for table, _, _ in ROW_STEP)


class _Refuse(Exception):
    """A journal or state problem found before any write; carries the refusal reason."""


def _restore_plan(args):
    """Validate the request's journal; return (workspace_id, {(table, id): originals}).

    Generations: a rolled-back step_slug leaves journal lines that a rerun repeats, so the
    first original per (table, id, column) wins. Raises _Refuse before anything is written.

    `args["journal"]` is a list or an iterator (the streamed journal, read record by record).
    The whole journal is validated here, before restore writes anything."""
    records = args.get("journal")
    if not isinstance(records, list) and not hasattr(records, "__next__"):
        raise _Refuse("journal_invalid")
    workspace_id, rows, seen = None, {}, False
    for record in records:
        seen = True
        if not isinstance(record, dict) or not isinstance(record.get("id"), str):
            raise _Refuse("journal_invalid")
        if record.get("kind") == "workspace":
            if workspace_id not in (None, record["id"]):
                raise _Refuse("journal_invalid")
            if record.get("slug") != args["old"]:
                raise _Refuse("journal_mismatch")
            workspace_id = record["id"]
            continue
        table, fields = record.get("table"), record.get("fields")
        if record.get("kind") != "row" or table not in RESTORE_COLUMNS:
            raise _Refuse("journal_invalid")
        columns = RESTORE_COLUMNS[table][1]
        if not isinstance(fields, dict) or not fields or not set(fields) <= set(columns):
            raise _Refuse("journal_invalid")
        if not any(columns[c] for c in fields):  # nothing to re-derive, so no safe guard
            raise _Refuse("journal_invalid")
        if table in ROW_TABLES and set(fields) != set(ROW_FIELDS):  # step_rows journals all
            raise _Refuse("journal_invalid")
        try:
            values = journal_values(record)
        except (TypeError, ValueError):  # bad base64 or a non-text binary value
            raise _Refuse("journal_invalid") from None
        originals = rows.setdefault((table, record["id"]), {})
        for column, value in values.items():
            originals.setdefault(column, value)
    if not seen:
        raise _Refuse("journal_empty")
    if workspace_id is None:
        raise _Refuse("workspace_record_missing")
    given = args.get("workspace_id")
    if given and str(given) != workspace_id:
        raise _Refuse("workspace_mismatch")
    return workspace_id, rows


def _restore_target(orm, old, new, workspace_id):
    """True if the slug must go back to OLD, False if it already has; refuse anything else."""
    rows = list(orm.models["workspace"].all_objects.values("pk", "slug", "deleted_at"))
    target = [r for r in rows if str(r["pk"]) == workspace_id and not r["deleted_at"]]
    if not target or target[0]["slug"] not in (old, new):
        raise _Refuse("workspace_mismatch")
    if any(r["slug"] == old and str(r["pk"]) != workspace_id for r in rows):  # deleted too
        raise _Refuse("old_slug_taken")
    return target[0]["slug"] == new


def _restore_row(orm, table, row_id, originals, workspace_id, old, new, hosts):
    """Restore one row if it still holds the rewrite; return "restored", "already" or a skip.

    The current values are compared with the originals (already restored) and with the
    re-derived rewrite (restore). Anything else is a newer edit, and is never overwritten.
    JSON null and SQL NULL both read as None, so None is never used to tell them apart."""
    key, columns = RESTORE_COLUMNS[table]
    manager = orm.models[key].all_objects
    owner = () if key in UNOWNED else ("workspace_id",)
    current = list(manager.filter(pk=row_id).values(*owner, *originals))
    if not current:
        return "missing"
    current = current[0]
    if owner and str(current["workspace_id"]) != workspace_id:
        return "other_workspace"
    if all(current[c] == v for c, v in originals.items()):
        return "already"
    expected = {
        c: _rewrite(originals[c], columns[c], old, new, hosts)[0] for c in originals if columns[c]
    }
    if any(current[c] != v for c, v in expected.items()):
        return "changed"
    # Guarded on the expected values: a write between the read and here updates nothing.
    if manager.filter(pk=row_id, **expected).update(**originals) != 1:
        return "changed"
    return "restored"


def restore(args, orm, emit):
    """Write each journalled original back with queryset `.update()`, in one transaction.

    The journal (the T5 records) arrives as `args["journal"]`: a list, or under the shipped
    tail an iterator over the lines the host streams on stdin after the program (the request
    only says `journal_stream` and how many records), so the program text does not grow with
    the journal. It is read and validated whole before the first write. The journal's
    workspace id must hold NEW (or OLD, once restored), and no other workspace may hold OLD.
    Rows that no longer hold the expected rewrite are skipped and reported, and the summary is
    then `ok:false, partial:true`.
    Never calls Live. Idempotent."""
    old, new = args["old"], args["new"]
    summary = {"event": "summary", "ok": False, "step": "restore"}
    try:
        workspace_id, rows = _restore_plan(args)
        slug_back = _restore_target(orm, old, new, workspace_id)
    except _Refuse as refusal:
        emit({"event": "refuse", "reason": str(refusal)})
        emit(summary)
        return False
    hosts = hosts_from_url(orm.settings.WEB_URL)
    counts = {"restored": 0, "already": 0}
    skips = []
    try:
        with orm.atomic():
            if slug_back:
                workspaces = orm.models["workspace"].all_objects
                if workspaces.filter(pk=workspace_id, slug=new).update(slug=old) != 1:
                    raise _Abort("slug_restore_failed")
            for (table, row_id), originals in sorted(rows.items()):
                outcome = _restore_row(orm, table, row_id, originals, workspace_id, old, new, hosts)
                if outcome in counts:
                    counts[outcome] += 1
                else:
                    skips.append({"event": "skip", "table": table, "id": row_id, "reason": outcome})
    except _Abort as stop:
        emit(stop.event)
        emit(summary)
        return False
    except Exception as exc:  # rolled back by atomic(); report the type only, never content
        emit({"event": "error", "reason": "write_failed", "detail": type(exc).__name__})
        emit(summary)
        return False
    for skip in skips:
        emit(skip)
    # A skipped row means the revert is not complete: ok:false with partial:true. The rows
    # restored above stay committed, so a rerun counts them as already restored.
    done = {**summary, "ok": not skips, **({"partial": True} if skips else {})}
    emit(
        {
            **done,
            "slug_restored": slug_back,
            "restored": counts["restored"],
            "already_restored": counts["already"],
            "skipped": len(skips),
            "workspace_id": workspace_id,
        }
    )
    return not skips


def health(args, orm, emit, probe=None):
    """Read-only: the API answers 200, NEW is held by exactly `workspace_id` and OLD by none.

    `workspace_id` (the journalled id) is required: without it, a NEW held by a workspace this
    rename never touched would pass. `probe()` returns the HTTP status of the API's
    /api/instances/; anything but 200, redirects included, fails. For a revert, the host passes
    the slugs swapped. Every check runs and is reported; any failure gives `summary ok:false`."""
    old, new, workspace_id = args["old"], args["new"], args.get("workspace_id")
    if not workspace_id:
        emit({"event": "refuse", "reason": "workspace_id_missing"})
        emit({"event": "summary", "ok": False, "step": "health"})
        return False
    try:
        api = probe is not None and probe() == 200
    except Exception:  # unreachable or timed out: a failed check, never a crash
        api = False
    results = [
        ("api", api),
        ("new_present", _live_slugs(orm, new) == [str(workspace_id)]),
        ("old_absent", not _live_slugs(orm, old)),
    ]
    for name, ok in results:
        emit({"event": "health", "check": name, "ok": ok})
    ok = all(ok for _, ok in results)
    emit({"event": "summary", "ok": ok, "step": "health"})
    return ok


# Whether each built-in Django session engine keeps sessions only in the cache.
SESSION_ENGINES = {
    "django.contrib.sessions.backends.cache": True,
    "django.contrib.sessions.backends.db": False,
    "django.contrib.sessions.backends.cached_db": False,  # the db copy survives a clear
    "django.contrib.sessions.backends.file": False,
    "django.contrib.sessions.backends.signed_cookies": False,
}


def flush_cache(args, orm, emit):
    """Clear the whole Django cache (`cache.clear()`), not pattern deletes, during the outage.

    `sessions_in_cache` tells the operator whether sign-ins are lost with it, from the known
    Django engines only (SESSION_ENGINES); any other engine is "unknown", never guessed. A
    non-default SESSION_CACHE_ALIAS is reported too. `dry_run` reports without clearing. The
    engine name itself is never emitted."""
    engine = getattr(orm.settings, "SESSION_ENGINE", None)
    alias = getattr(orm.settings, "SESSION_CACHE_ALIAS", "default")
    summary = {"event": "summary", "ok": False, "step": "cache"}
    cleared = not args.get("dry_run")
    if cleared:
        try:
            orm.cache.clear()
        except Exception as exc:  # report the type only
            emit({"event": "error", "reason": "cache_clear_failed", "detail": type(exc).__name__})
            emit(summary)
            return False
    done = {**summary, "ok": True, "cleared": cleared}
    done["sessions_in_cache"] = SESSION_ENGINES.get(engine, "unknown")
    if alias != "default":
        done["session_cache_alias"] = str(alias)
    emit(done)
    return True
