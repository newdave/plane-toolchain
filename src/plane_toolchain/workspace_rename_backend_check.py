"""Read-only operations of the workspace rename snippet: the schema probe, `check` and `slugs`.

`check` validates the rename and reports the planned rewrites, the columns apply would leave
unfixed and the rows it would not rebuild. Nothing is written.
"""

# Dependencies below exist in the Plane backend image, not in this project's environment.
# pyright: reportMissingImports=false, reportUndefinedVariable=false
# ruff: noqa: F821

if "validate_slug" not in globals():  # absent only when imported outside the shipped snippet
    from plane_toolchain.workspace_rename_match import (  # noqa: F401
        hosts_from_url,
    )

    # Imported by name, so each part holds its own PROGRESS_EVERY; tests patch it in every part.
    from plane_toolchain.workspace_rename_backend_scope import (  # noqa: F401
        BINARY_COLUMNS,
        DERIVED_COLUMNS,
        MAX_IDS,
        PROGRESS_EVERY,
        REBUILD_FIELDS,
        REBUILD_TABLES,
        REWRITE_SCOPE,
        SLUG_STEP,
        STALE_BINARY,
        UNOWNED,
        _count,
        _owned,
        _rewrite,
        _scope,
        _stale,
        _workspace_id,
    )


def _plan(orm, workspace_id, old, hosts, emit):
    planned = rebuild = 0
    for table, key, columns in REWRITE_SCOPE:
        names = [c for c, _ in columns]
        owner = () if key in UNOWNED else ("workspace_id",)
        rows = orm.models[key].all_objects.filter(**_scope(key, workspace_id))
        rows = rows.values("pk", *owner, *names).iterator()
        for scanned, row in enumerate(rows, 1):
            if scanned % PROGRESS_EVERY == 0:
                emit({"event": "progress"})
            if not _owned(key, row, workspace_id, old):
                continue
            for column, kind in columns:
                n = _count(row[column], kind, old, hosts)
                if not n:
                    continue
                planned += 1
                event = {
                    "event": "plan",
                    "table": table,
                    "id": str(row["pk"]),
                    "field": column,
                    "count": n,
                }
                if table in REBUILD_TABLES:
                    event["rebuild"] = list(REBUILD_FIELDS)
                    rebuild += 1
                emit(event)
    return planned, rebuild


def _report(emit, table, column, ids, reason):
    """Emit one unfixed event: ids only, capped, never row content."""
    emit(
        {
            "event": "unfixed",
            "table": table,
            "column": column,
            "reason": reason,
            "count": len(ids),
            "ids": ids[:MAX_IDS],
            **({"truncated": True} if len(ids) > MAX_IDS else {}),
        }
    )


def _not_rebuilt(orm, workspace_id, old, new, hosts, emit):
    """Count (and report by id) the rows step_slug will rewrite but whose stored editor binary
    it leaves holding OLD. Read-only; mirrors step_slug's row selection."""
    table, key, column = STALE_BINARY
    columns = next(c for t, _, c in SLUG_STEP if t == table)
    names = [c for c, _ in columns]
    rows = orm.models[key].all_objects.filter(**_scope(key, workspace_id))
    rows = rows.values("pk", "workspace_id", *names, column).iterator()
    ids = []
    for scanned, row in enumerate(rows, 1):
        if scanned % PROGRESS_EVERY == 0:
            emit({"event": "progress"})
        if not _stale(table, row) or not _owned(key, row, workspace_id, old):
            continue
        if any(_rewrite(row[c], kind, old, new, hosts)[1] for c, kind in columns):
            ids.append(str(row["pk"]))
    if ids:
        emit(
            {
                "event": "not_rebuilt",
                "table": table,
                "column": column,
                "count": len(ids),
                "ids": ids[:MAX_IDS],
                **({"truncated": True} if len(ids) > MAX_IDS else {}),
            }
        )
    return len(ids)


def _unfixed(orm, workspace_id, old, hosts, emit):
    """Report hits apply will not change; never change them.

    In-scope columns are rewritten only for the old workspace, so hits in other workspaces are
    reported as `other_workspace`. Hits in tables outside the scope are `out_of_scope`.
    """
    in_scope = {(t, c) for t, _, cols in REWRITE_SCOPE for c, _ in cols}
    in_scope |= {(t, c) for t, cols in DERIVED_COLUMNS.items() for c in cols}
    total = 0
    for table, key, columns in REWRITE_SCOPE:
        for column, kind in columns:
            owner = () if key in UNOWNED else ("workspace_id",)
            rows = orm.models[key].all_objects.values("pk", *owner, column).iterator()
            ids = []
            for scanned, r in enumerate(rows, 1):
                if scanned % PROGRESS_EVERY == 0:
                    emit({"event": "progress"})
                if not _owned(key, r, workspace_id, old) and _count(r[column], kind, old, hosts):
                    ids.append(str(r["pk"]))
            if ids:
                total += len(ids)
                _report(emit, table, column, ids, "other_workspace")
    for db_table, model, attname, column, kind in orm.text_columns():
        if (db_table, column) in in_scope:
            continue
        ids = []
        for scanned, r in enumerate(model.all_objects.values("pk", attname).iterator(), 1):
            if scanned % PROGRESS_EVERY == 0:
                emit({"event": "progress"})
            if _count(r[attname], kind, old, hosts):
                ids.append(str(r["pk"]))
        if ids:
            total += len(ids)
            _report(emit, db_table, column, ids, "out_of_scope")
    return total


def _expected_schema():
    """What the snippet assumes of Plane CE's models: {model key: (table, {field: kind})}.

    Kinds: "text" (html, stripped text, slug), "json" (must be jsonb), "binary" (bytea) or None
    (the field only has to exist). Built from the scope tables above, so a new column added to a
    step is probed without a second list."""
    kinds = {"html": "text", "text": "text", "json": "json"}
    schema = {key: (table, {}) for table, key, _ in REWRITE_SCOPE}
    schema["workspace"] = ("workspaces", {"slug": "text", "deleted_at": None})
    for table, key, columns in (*REWRITE_SCOPE, *SLUG_STEP):
        for column, kind in columns:
            schema[key][1][column] = kinds[kind]
        if key not in UNOWNED:
            schema[key][1]["workspace_id"] = None
    for table, key, _ in REWRITE_SCOPE:
        for column in DERIVED_COLUMNS.get(table, ()):
            kind = "json" if column.endswith("_json") else "text"
            kind = "binary" if column in BINARY_COLUMNS else kind
            schema[key][1][column] = kind
    return schema


def probe_models(orm, emit):
    """Read-only: check each assumed model, table, manager and field against Plane's `_meta`.

    Reports every mismatch by model and field name (`mismatch` events with the reason, and the
    expected and found kind where they differ), never row content, then a summary. A model the
    ORM does not carry is a `missing` mismatch with no field."""
    wanted_db = {"json": "jsonb", "binary": "bytea"}
    bad = False

    def mismatch(model, field, reason, **detail):
        nonlocal bad
        bad = True
        emit({"event": "mismatch", "model": model, "field": field, "reason": reason, **detail})

    for key, (table, fields) in sorted(_expected_schema().items()):
        if key not in orm.models:
            mismatch(key, "", "missing")
            continue
        found_table = orm.table_name(key)
        if found_table != table:
            mismatch(key, "", "table", expected=table, found=found_table)
        for field, kind in sorted(fields.items()):
            found = orm.describe(key, field)
            if found is None:
                mismatch(key, field, "missing")
            elif kind and found["kind"] != kind:
                mismatch(key, field, "kind", expected=kind, found=found["kind"])
            elif kind in wanted_db and found["db_type"] != wanted_db[kind]:
                mismatch(key, field, "db_type", expected=wanted_db[kind], found=found["db_type"])
        # ASSUMPTION (see UNOWNED): these models have no workspace column; one would scope them.
        for field in ("workspace", "workspace_id") if key in UNOWNED else ():
            if orm.describe(key, field) is not None:
                mismatch(key, field, "unexpected")
    emit({"event": "summary", "ok": not bad, "step": "probe"})
    return not bad


def _probe_quietly(orm, emit):
    """Run probe_models for check: mismatch events pass through, the probe's own summary does
    not (check ends with its own). True when every assumption holds."""
    events = []
    ok = probe_models(orm, events.append)
    for event in events:
        if event["event"] != "summary":
            emit(event)
    return ok


def check(args, orm, emit):
    """Read-only: validate the rename and report planned rewrites. True if apply may run."""
    old, new = args["old"], args["new"]
    if not _probe_quietly(orm, emit):
        emit({"event": "summary", "ok": False})
        return False
    hosts = hosts_from_url(orm.settings.WEB_URL)
    workspace_id = _workspace_id(orm, old, new, emit)
    if workspace_id is None:
        emit({"event": "summary", "ok": False})
        return False
    planned, rebuild = _plan(orm, workspace_id, old, hosts, emit)
    unfixed = _unfixed(orm, workspace_id, old, hosts, emit)
    stale = _not_rebuilt(orm, workspace_id, old, new, hosts, emit)
    emit(
        {
            "event": "summary",
            "ok": True,
            "planned": planned,
            "rebuild": rebuild,
            "unfixed": unfixed,
            "not_rebuilt": stale,
        }
    )
    return True


def slugs(args, orm, emit):
    """Read-only and cheap: validate OLD and NEW as `check` does, with no row scan."""
    ok = _workspace_id(orm, args["old"], args["new"], emit) is not None
    emit({"event": "summary", "ok": ok, "step": "slugs"})
    return ok
