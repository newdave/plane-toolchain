"""Pages visibility and permissions by role."""

import pytest
from support_pages_backend import (
    EXPECTED_MODEL_FIELDS,
    PAGES,
    STAMP,
    _pages_view,
    _visible_ids,
)


def test_member_sees_own_pages_and_public_pages_of_others_only(monkeypatch):
    # Non-owner PATCH on a public page is allowed by Plane (members edit public pages).
    assert _visible_ids(monkeypatch) == ["other-public", "own-private", "own-public"]


def test_another_owners_private_page_is_not_visible_to_patch_or_get(monkeypatch):
    view, _, http404 = _pages_view(monkeypatch, pages=PAGES)
    view.request.data = {
        "description_html": "<p>x</p>",
        "expected_updated_at": STAMP,
        "force": True,
    }
    with pytest.raises(http404):
        view.patch(view.request, "w", "x", page_id="other-private")
    with pytest.raises(http404):
        view.get(view.request, "w", "x", page_id="other-private")


def test_non_owner_can_retrieve_a_public_page(monkeypatch):
    view, _, _ = _pages_view(monkeypatch, pages=PAGES)
    assert view.get(view.request, "w", "x", page_id="other-public").data["detail"]["id"] == (
        "other-public"
    )


def test_guest_without_guest_view_all_features_sees_only_own_pages(monkeypatch):
    ids = _visible_ids(monkeypatch, guest=True, guest_flag=False)
    assert ids == ["own-private", "own-public"]


def test_guest_with_guest_view_all_features_sees_public_pages(monkeypatch):
    # Guests still cannot PATCH: the view enforces the admin/member role (require_writer).
    ids = _visible_ids(monkeypatch, guest=True, guest_flag=True)
    assert ids == ["other-public", "own-private", "own-public"]


def test_pages_view_is_gated_by_plane_page_permission_and_authentication(monkeypatch):
    # Role checks (admin/member PATCH and POST, guest read only) live in Plane's
    # ProjectPagePermission; the view must keep it and fail closed if CE changes it.
    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    view = pages_backend.routes()[1][0][1]
    import sys

    perms = view.permission_classes
    assert perms[0] is sys.modules["rest_framework.permissions"].IsAuthenticated
    assert [c.__name__ for c in perms[1:]] == ["Permission"]
    sys.modules["plane.app.views.page.base"].PageViewSet.permission_classes = []
    with pytest.raises(RuntimeError, match="permission contract changed"):
        pages_backend.routes()


def test_detail_route_allows_get_and_patch_only(monkeypatch):
    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    args, _ = pages_backend.routes()[1]
    assert args[0].endswith("<uuid:page_id>/")
    assert args[1].allowed == ["get", "patch"]


def test_permission_kwargs_are_the_literal_view_kwargs_reads():
    from plane_toolchain.pages_backend import PERMISSION_KWARGS, permission_kwargs

    source = 'a = view.kwargs.get("slug")\nb = view.kwargs["page_id"]\nview.kwargs.get("slug")'
    assert permission_kwargs(source) == ("page_id", "slug")
    assert permission_kwargs('key = "pk"\nview.kwargs.get(key)') is None
    assert permission_kwargs("kw = view.kwargs\nkw.get('pk')") is None
    assert permission_kwargs('self.kwargs.get("pk")') is None
    assert permission_kwargs("def broken(:") is None
    assert permission_kwargs('getattr(view, "kwargs")["pk"]') is None
    assert permission_kwargs('request.parser_context["kwargs"]["pk"]') is None
    assert permission_kwargs('vars(view)["kwargs"].get("pk")') is None
    assert PERMISSION_KWARGS == ("page_id", "project_id", "slug")


def test_permission_kwargs_ignore_docstrings_comments_and_kwargs_parameters():
    from plane_toolchain.pages_backend import permission_kwargs

    source = """
    class Permission:
        \"\"\"Reads view.kwargs["slug"], view.kwargs["pk"] and friends from the kwargs.\"\"\"

        def has_permission(self, request, view, **kwargs):
            # kwargs: slug, page_id and project_id come from view.kwargs.
            logger.debug("view.kwargs %s", kwargs)
            slug = view.kwargs.get("slug")
            page_id = view.kwargs.get("page_id")
            return view.kwargs.get("project_id"), slug, page_id
    """
    assert permission_kwargs(source) == ("page_id", "project_id", "slug")


@pytest.mark.parametrize("tag", ["v1.4.3", "v1.5.1"])
def test_permission_kwargs_of_the_ce_has_permission_reads(tag):
    # has_permission's kwargs reads, copied from CE v1.4.3 and v1.5.1
    # apps/api/plane/app/permissions/page.py (the rest of the class reads no kwargs).
    from plane_toolchain.pages_backend import PERMISSION_KWARGS, permission_kwargs

    source = """
    class ProjectPagePermission(BasePermission):
        def has_permission(self, request, view):
            if request.user.is_anonymous:
                return False

            user_id = request.user.id
            slug = view.kwargs.get("slug")
            page_id = view.kwargs.get("page_id")
            project_id = view.kwargs.get("project_id")
            return slug, page_id, project_id, user_id
    """
    assert permission_kwargs(source) == PERMISSION_KWARGS


@pytest.mark.parametrize(
    "source",
    [
        'def has_permission(self, request, view):\n    return view.kwargs.get("pk")\n',
        'def has_permission(self, request, view):\n    return view.kwargs.get("slug")\n',
        "def has_permission(self, request, view):\n"
        '    return [view.kwargs.get(n) for n in ("slug", "page_id", "project_id")]\n',
        "def has_permission(self, request, view):\n"
        '    return [view.kwargs.get(n) for n in ("slug", "page_id", "project_id", "pk")]\n',
        'def has_permission(self, request, view):\n    return view.kwargs.get("pk"), '
        'view.kwargs.get("slug"), view.kwargs.get("page_id"), view.kwargs.get("project_id")\n',
        None,
    ],
)
def test_startup_fails_if_plane_page_permission_reads_other_kwargs(monkeypatch, source):
    # Verified at CE v1.4.3 and v1.5.1: ProjectPagePermission reads slug, project_id and
    # page_id, which the routes pass. Any other read could pass vacuously: fail closed.
    import inspect
    import sys

    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    permission = sys.modules["plane.app.permissions"].ProjectPagePermission
    real = inspect.getsource

    def getsource(obj):
        if obj is not permission:
            return real(obj)
        if source is None:
            raise OSError("could not get source code")
        return source

    monkeypatch.setattr(inspect, "getsource", getsource)
    with pytest.raises(RuntimeError) as failure:
        pages_backend.routes()
    assert str(failure.value) == pages_backend.PERMISSION_KWARGS_CHANGED
    assert "pk" not in str(failure.value)


def test_context_keys_are_the_literal_self_context_reads():
    from plane_toolchain.pages_backend import CONTEXT_KEYS, context_keys

    source = """
    def create(self, validated_data):
        '''Reads self.context["pk"] and the context.'''
        a = self.context["project_id"]  # context: owned_by_id
        return a, self.context.get("owned_by_id")
    """
    assert context_keys(source) == ("owned_by_id", "project_id")
    assert context_keys('ctx = self.context\nctx.get("a")') is None
    assert context_keys('other.context.get("a")') is None
    assert context_keys("self.context.get(key)") is None
    assert context_keys('getattr(self, "context")["a"]') is None
    assert context_keys("def broken(:") is None
    assert CONTEXT_KEYS == (
        "description_binary",
        "description_html",
        "description_json",
        "owned_by_id",
        "project_id",
    )


@pytest.mark.parametrize(
    ("model", "field"),
    [
        ("Page", "description_json"),
        ("Page", "is_locked"),
        ("Page", "project_pages"),
        ("Page", "workspace"),
        ("Page", "created_by"),
        ("ProjectPage", "deleted_at"),
        ("ProjectPage", "project"),
        ("Workspace", "slug"),
        ("PageVersion", "last_saved_at"),
        ("PageVersion", "owned_by"),
        ("Project", "guest_view_all_features"),
        ("ProjectMember", "role"),
    ],
)
def test_startup_fails_if_a_used_model_field_is_gone(monkeypatch, model, field):
    import sys

    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    meta = getattr(sys.modules["plane.db.models"], model)._meta
    monkeypatch.setattr(meta, "fields", meta.fields - {field})
    with pytest.raises(RuntimeError, match=f"Plane {model} model has no field {field}$"):
        pages_backend.routes()


def test_startup_field_table_covers_every_field_the_adapter_touches():
    from plane_toolchain import pages_backend

    # Compared with a hand-written list, so a field dropped from MODEL_FIELDS is caught.
    table = {model: set(fields) for model, fields in pages_backend.MODEL_FIELDS}
    assert table == EXPECTED_MODEL_FIELDS


def test_startup_accepts_the_verified_page_fields_and_context_keys(monkeypatch):
    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    assert len(pages_backend.routes()) == 2


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('"owned_by_id"', '"owner_id"', "does not read context key owned_by_id"),
        ('"description_html"', '"description"', "does not read context key description_html"),
    ],
)
def test_startup_fails_if_a_serializer_context_key_changes(monkeypatch, old, new, message):
    import inspect
    import sys

    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    serializer = sys.modules["plane.app.serializers"].PageSerializer
    real = inspect.getsource
    source = inspect.getsource(serializer.create).replace(old, new)

    def getsource(obj):
        return source if obj is serializer.create else real(obj)

    monkeypatch.setattr(inspect, "getsource", getsource)
    with pytest.raises(RuntimeError, match=message):
        pages_backend.routes()


@pytest.mark.parametrize(
    "source",
    [
        None,
        "def create(self, v):\n    return self.context\n",
        "def create(self, v):\n    return [self.context[k] for k in KEYS]\n",
        "def create(self, v):\n    return [self.context[k] for k in "
        '("project_id", "owned_by_id", "description_html", "description_json", '
        '"description_binary", "extra")]\n',
        "def create(self, v):\n    return self.context['project_id'], self.context['owned_by_id'], "
        "self.context['description_html'], self.context['description_json'], "
        "self.context['description_binary'], self.context['extra']\n",
    ],
)
def test_startup_fails_if_serializer_create_reads_unlisted_or_unreadable_context(
    monkeypatch, source
):
    import inspect
    import sys

    from plane_toolchain import pages_backend

    _pages_view(monkeypatch)
    serializer = sys.modules["plane.app.serializers"].PageSerializer
    real = inspect.getsource

    def getsource(obj):
        if obj is not serializer.create:
            return real(obj)
        if source is None:
            raise OSError("could not get source code")
        return source

    monkeypatch.setattr(inspect, "getsource", getsource)
    with pytest.raises(RuntimeError) as failure:
        pages_backend.routes()
    assert str(failure.value) == pages_backend.CONTEXT_KEYS_CHANGED
    assert "extra" not in str(failure.value)
