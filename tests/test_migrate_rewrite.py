"""HTML rewriting for backfill: mentions, CE links, embedded images (pure, offline)."""

from __future__ import annotations

import pytest

from plane_toolchain.migrate.rewrite import (
    IMAGE_PLACEHOLDER,
    RewriteContext,
    app_url_for,
    rewrite_html,
)
from plane_toolchain.migrate.state import State

CEPID = "11111111-1111-1111-1111-111111111111"
CEW = "22222222-2222-2222-2222-222222222222"
CEPAGE = "33333333-3333-3333-3333-333333333333"


@pytest.fixture
def ctx(tmp_path):
    st = State(tmp_path / "s.json")
    st.put("member", "u1", "cu1")
    st.put("project", CEPID, "cloud-p")
    st.put("workitem", CEW, "cloud-w")
    st.put("page", CEPAGE, "cloud-page")
    return RewriteContext(
        state=st,
        ce_url="https://ce.example.test",
        ce_workspace="cews",
        app_url="https://app.example.test",
        cloud_workspace="cloudws",
    )


def test_empty_and_plain_text_unchanged(ctx):
    assert rewrite_html("", ctx).html == ""
    r = rewrite_html("<p>a &amp; b &lt;c&gt; &#169; &copy;</p><!-- c --><br/>", ctx)
    assert r.html == "<p>a &amp; b &lt;c&gt; &#169; &copy;</p><!-- c --><br/>"
    assert r.images == 0 and r.mentions == 0 and r.links == 0


def test_mention_rewritten(ctx):
    html = '<p>hi <mention-component entity_identifier="u1" entity_name="user_mention" id="x"></mention-component></p>'
    r = rewrite_html(html, ctx)
    assert 'entity_identifier="cu1"' in r.html
    assert 'entity_name="user_mention"' in r.html and 'id="x"' in r.html
    assert r.mentions == 1 and r.unmapped_mentions == []


def test_unmapped_mention_left_and_reported(ctx):
    html = (
        '<mention-component entity_identifier="zzz" entity_name="user_mention"></mention-component>'
    )
    r = rewrite_html(html, ctx)
    assert r.html == html
    assert r.unmapped_mentions == ["zzz"]


def test_non_user_mention_untouched(ctx):
    html = (
        '<mention-component entity_identifier="u1" entity_name="issue_mention"></mention-component>'
    )
    assert rewrite_html(html, ctx).html == html


def test_work_item_and_page_links_rewritten(ctx):
    html = (
        f'<p><a href="https://ce.example.test/cews/projects/{CEPID}/issues/{CEW}/">w</a> '
        f'<a href="https://ce.example.test/cews/projects/{CEPID}/pages/{CEPAGE}">p</a></p>'
    )
    r = rewrite_html(html, ctx)
    assert 'href="https://app.example.test/cloudws/projects/cloud-p/issues/cloud-w/"' in r.html
    assert 'href="https://app.example.test/cloudws/projects/cloud-p/pages/cloud-page"' in r.html
    assert ">w</a>" in r.html
    assert r.links == 2 and r.unmapped_links == []


def test_unmapped_ce_link_left_and_reported(ctx):
    other = "44444444-4444-4444-4444-444444444444"
    html = f'<a href="https://ce.example.test/cews/projects/{CEPID}/issues/{other}">x</a>'
    r = rewrite_html(html, ctx)
    assert r.html == html
    assert r.unmapped_links == [f"issue:{other}"]


def test_browse_link_reported_not_rewritten(ctx):
    html = '<a href="https://ce.example.test/cews/browse/PROJ-7/">x</a>'
    r = rewrite_html(html, ctx)
    assert r.html == html
    assert r.unmapped_links == ["browse:PROJ-7"]


def test_foreign_links_untouched(ctx):
    html = '<a href="https://other.example.test/cews/projects/x/issues/y">x</a><a>no href</a>'
    r = rewrite_html(html, ctx)
    assert r.html == html and r.unmapped_links == []


def test_image_component_replaced_and_counted(ctx):
    html = '<p>a</p><image-component src="abc" width="10"></image-component><p>b</p>'
    r = rewrite_html(html, ctx)
    assert r.html == f"<p>a</p>{IMAGE_PLACEHOLDER}<p>b</p>"
    assert IMAGE_PLACEHOLDER == "<p><em>[image not migrated]</em></p>"
    assert r.images == 1


def test_image_component_selfclosing_and_nested_children(ctx):
    html = '<image-component src="a"/><image-component src="b"><span>x</span></image-component>t'
    r = rewrite_html(html, ctx)
    assert r.html == IMAGE_PLACEHOLDER * 2 + "t"
    assert r.images == 2


def test_img_with_ce_asset_replaced_other_img_kept(ctx):
    html = (
        '<img src="https://ce.example.test/api/assets/v2/x/">'
        '<img src="/api/assets/v2/y/">'
        '<img src="https://cdn.example.org/pic.png">'
    )
    r = rewrite_html(html, ctx)
    assert r.html == IMAGE_PLACEHOLDER * 2 + '<img src="https://cdn.example.org/pic.png">'
    assert r.images == 2


def test_app_url_for():
    assert app_url_for("https://api.plane.so") == "https://app.plane.so"
    assert app_url_for("https://cloud.example.test/") == "https://cloud.example.test"


def test_rewrite_is_idempotent_on_output(ctx):
    html = (
        '<mention-component entity_identifier="u1" entity_name="user_mention"></mention-component>'
    )
    once = rewrite_html(html, ctx).html
    twice = rewrite_html(once, ctx)
    # cu1 is not a CE id: reported, text unchanged
    assert twice.html == once
