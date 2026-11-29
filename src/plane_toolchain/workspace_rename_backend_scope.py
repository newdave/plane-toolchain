"""Shared scope tables and row helpers of the workspace rename snippet.

What check, apply and restore agree on: which tables and columns are rewritten, the page and
progress sizes, and the small helpers that scope a queryset, rewrite a value and read the live
slugs. It ships after `workspace_rename_match.py` and ahead of the other backend parts; see
`workspace_rename.SNIPPET_PARTS` for the order.
"""

# Dependencies below exist in the Plane backend image, not in this project's environment.
# pyright: reportMissingImports=false, reportUndefinedVariable=false
# ruff: noqa: F821

if "validate_slug" not in globals():  # absent only when imported outside the shipped snippet
    from plane_toolchain.workspace_rename_match import (  # noqa: F401
        rewrite_html,
        rewrite_json_slug,
        scan_json,
        scan_text,
        validate_slug,
    )


# Rows rewritten by apply: (db table, model key, ((column, kind), ...)). Kind "html" is text
# with links, "json" a JSON document. Work items and Pages also rebuild the editor fields.
REWRITE_SCOPE = (
    ("issues", "issue", (("description_html", "html"),)),
    ("pages", "page", (("description_html", "html"),)),
    ("issue_comments", "comment", (("comment_html", "html"),)),
    ("notifications", "notification", (("data", "json"),)),
    # ASSUMPTION: comments link to a `Description` row (model `Description`, table
    # `descriptions`) that carries its own description_html and a workspace_id.
    ("descriptions", "description", (("description_html", "html"),)),
    # ASSUMPTION: model `EmailNotificationLog`, table `email_notification_logs`, has no
    # workspace column; a row belongs to OLD when its data names `workspace_slug` OLD.
    ("email_notification_logs", "email_log", (("data", "json"),)),
)


REBUILD_FIELDS = ("description_json", "description_binary", "description_stripped")


REBUILD_TABLES = ("issues", "pages")  # step_rows rebuilds these through Live


# Columns apply derives from a rewritten column on in-scope rows; never unfixed.
DERIVED_COLUMNS = {
    "issues": REBUILD_FIELDS,
    "pages": REBUILD_FIELDS,
    "descriptions": REBUILD_FIELDS,
    # IssueComment has no comment_binary in Plane CE v1.4.3: its editor binary lives on the
    # linked Description row.
    "issue_comments": ("comment_json", "comment_stripped"),
}


MAX_IDS = 50


UNOWNED = ("email_log",)  # models without a workspace column


# step_slug rewrites these in the slug transaction, without Live: html by rewrite_html, plain
# text by rewrite_html (only own-host absolute URLs can match), JSON by rewrite_json_slug.
SLUG_STEP = (
    (
        "issue_comments",
        "comment",
        (("comment_html", "html"), ("comment_stripped", "text"), ("comment_json", "json")),
    ),
    (
        "descriptions",
        "description",
        (
            ("description_html", "html"),
            ("description_stripped", "text"),
            ("description_json", "json"),
        ),
    ),
    ("notifications", "notification", (("data", "json"),)),
    ("email_notification_logs", "email_log", (("data", "json"),)),
)


# step_slug rewrites a Description row without Live, so a stored editor binary keeps OLD.
# IssueComment has no binary column in Plane CE v1.4.3 (PTC-83): its binary is the Description's.
STALE_BINARY = ("descriptions", "description", "description_binary")


# step_rows rebuilds work items and Pages through Live, with these variants.
ROW_STEP = (("issues", "issue", "rich"), ("pages", "page", "document"))


ROW_FIELDS = ("description_html", *REBUILD_FIELDS)


# Journalled as base64 text; journal_values decodes them back to bytes.
BINARY_COLUMNS = ("description_binary",)


PAGE_SIZE = 200


PROGRESS_EVERY = 500  # rows scanned between `progress` events (they re-arm the host's deadline)


def _scope(key, workspace_id):
    """Queryset lookup for a model's rows in the workspace."""
    return {} if key in UNOWNED else {"workspace_id": workspace_id}


def _owned(key, row, workspace_id, old):
    if key in UNOWNED:
        return isinstance(row["data"], (dict, list)) and scan_json(row["data"], old)["slug"] > 0
    return str(row["workspace_id"]) == workspace_id


def _count(value, kind, old, hosts):
    """Total matches in one stored value; other value types count zero."""
    if isinstance(value, str):
        return sum(scan_text(value, old, hosts).values())
    if kind == "json" and isinstance(value, (dict, list)):
        return sum(scan_json(value, old, hosts).values())
    return 0


def _workspace_id(orm, old, new, emit):
    """Validate OLD and NEW; return the OLD workspace id, or None after emitting refusals."""
    rows = list(orm.models["workspace"].all_objects.values("pk", "slug", "deleted_at"))
    taken = {r["slug"] for r in rows}  # soft-deleted rows included
    current = [r for r in rows if r["slug"] == old and not r["deleted_at"]]
    ok = True
    if not current:
        emit({"event": "refuse", "reason": "old_missing_or_deleted"})
        ok = False
    try:
        validate_slug(new, orm.restricted_slugs, taken)
    except ValueError as exc:
        emit({"event": "refuse", "reason": "new_slug_invalid", "detail": str(exc)})
        ok = False
    return str(current[0]["pk"]) if ok else None


def _stale(table, row):
    """Whether step_slug leaves a stored editor binary on this rewritten row stale."""
    return table == STALE_BINARY[0] and bool(row[STALE_BINARY[2]])


def _rewrite(value, kind, old, new, hosts):
    """Return (value, count) for one stored value; other value types are left alone."""
    if kind in ("html", "text") and isinstance(value, str):
        return rewrite_html(value, old, new, hosts)
    if kind == "json" and isinstance(value, (dict, list)):
        return rewrite_json_slug(value, old, new, hosts)
    return value, 0


def _live_slugs(orm, slug):
    rows = orm.models["workspace"].all_objects.values("pk", "slug", "deleted_at")
    return [str(r["pk"]) for r in rows if r["slug"] == slug and not r["deleted_at"]]
