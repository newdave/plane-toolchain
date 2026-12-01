import json
import os
import stat

import httpx2
import pytest
from plane_toolchain.migrate import __main__ as cli
from plane_toolchain.migrate import http
from plane_toolchain.migrate.config import ConfigError, MigrateConfig, load_config
from plane_toolchain.migrate.state import State

KEY = "secret-key-AAA"
KEY2 = "secret-key-BBB"
BASE = "https://plane.example.test"


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, s):
        self.sleeps.append(s)
        self.now += s


def make(handler, cls=http.WriteClient, keys=(KEY,), rpm=60, clock=None):
    clock = clock or Clock()
    c = cls(
        BASE,
        "ws",
        keys,
        rpm,
        transport=httpx2.MockTransport(handler),
        clock=clock.time,
        sleep=clock.sleep,
        wall=clock.time,
    )
    return c, clock


def ok(data, **headers):
    return httpx2.Response(200, json=data, headers=headers)


# --- limiter ---


def test_limiter_interval_pacing():
    clock = Clock()
    lim = http.Limiter(60, clock.time, clock.sleep, clock.time)
    lim.acquire()
    lim.acquire()
    lim.acquire()
    assert clock.sleeps == [1.0, 1.0]


def test_limiter_header_pacing_waits_for_reset():
    clock = Clock()
    lim = http.Limiter(6000, clock.time, clock.sleep, clock.time)
    lim.observe({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1030"})
    lim.acquire()
    assert clock.sleeps == [30.0]


def test_limiter_halves_on_throttle_down_to_floor():
    clock = Clock()
    lim = http.Limiter(400, clock.time, clock.sleep, clock.time)
    assert lim.rpm == 400
    lim.throttled()
    assert lim.rpm == 200
    for _ in range(20):
        lim.throttled()
    assert lim.rpm == http.MIN_RPM


def test_limiter_recovers_gradually_to_target_only():
    clock = Clock()
    lim = http.Limiter(400, clock.time, clock.sleep, clock.time)
    lim.throttled()
    lim.succeeded()
    assert 200 < lim.rpm < 210
    for _ in range(1000):
        lim.succeeded()
    assert lim.rpm == 400


def test_client_slows_after_429_and_retries_more_than_5xx_budget():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) <= http.MAX_RETRIES + 2:
            return httpx2.Response(429)
        return ok({"id": "z"})

    c, clock = make(handler, rpm=400)
    assert c.get("x/") == {"id": "z"}
    assert c._limiters[0].rpm < 400


def test_limiter_ignores_bad_or_positive_headers():
    clock = Clock()
    lim = http.Limiter(6000, clock.time, clock.sleep, clock.time)
    lim.observe({})
    lim.observe({"x-ratelimit-remaining": "x", "x-ratelimit-reset": "y"})
    lim.observe({"x-ratelimit-remaining": "5", "x-ratelimit-reset": "9999"})
    assert lim.wait_time() == 0


# --- pagination ---


def test_get_all_follows_cursors():
    pages = {
        None: {"results": [1, 2], "next_cursor": "c1", "next_page_results": True},
        "c1": {"results": [3], "next_cursor": "c2", "next_page_results": False},
    }
    seen = []

    def handler(req):
        seen.append(req.url.params.get("per_page"))
        assert req.url.path == "/api/v1/workspaces/ws/projects/"
        return ok(pages[req.url.params.get("cursor")])

    c, _ = make(handler)
    assert c.get_all("projects/") == [1, 2, 3]
    assert seen == ["100", "100"]


def test_get_all_refuses_repeated_cursor():
    def handler(req):
        return ok({"results": [1], "next_cursor": "same", "next_page_results": True})

    c, _ = make(handler)
    with pytest.raises(http.ApiError, match="repeated cursor"):
        c.get_all("x/")


def test_get_all_stops_at_page_limit(monkeypatch):
    monkeypatch.setattr(http, "MAX_PAGES", 3)
    n = iter(range(100))

    def handler(req):
        return ok({"results": [1], "next_cursor": f"c{next(n)}", "next_page_results": True})

    c, _ = make(handler)
    with pytest.raises(http.ApiError, match="more than 3 pages"):
        c.get_all("x/")


def test_get_all_plain_list_and_missing_cursor():
    c, _ = make(lambda r: ok([1, 2]))
    assert c.get_all("x/") == [1, 2]
    c, _ = make(lambda r: ok({"results": [1], "next_page_results": True}))
    assert c.get_all("x/") == [1]


# --- retries ---


def test_get_retried_on_503():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx2.Response(503) if len(calls) < 3 else ok({"a": 1})

    c, clock = make(handler)
    assert c.get("x/") == {"a": 1}
    assert len(calls) == 3
    assert 1.0 in clock.sleeps and 2.0 in clock.sleeps


def test_post_not_retried_on_503_or_read_timeout():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx2.Response(503)

    c, _ = make(handler)
    with pytest.raises(http.ApiError, match="503"):
        c.post("x/", json={})
    assert len(calls) == 1

    def timeout(req):
        calls.append(1)
        raise httpx2.ReadTimeout("slow", request=req)

    calls.clear()
    c, _ = make(timeout)
    with pytest.raises(http.ApiError, match="ReadTimeout"):
        c.post("x/", json={})
    assert len(calls) == 1


def test_get_retried_on_transport_error_then_gives_up():
    calls = []

    def handler(req):
        calls.append(1)
        raise httpx2.ReadTimeout("slow", request=req)

    c, _ = make(handler)
    with pytest.raises(http.ApiError):
        c.get("x/")
    assert len(calls) == http.MAX_RETRIES + 1


def test_write_retried_on_connect_error_and_429_honours_retry_after():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            raise httpx2.ConnectError("no", request=req)
        if len(calls) == 2:
            return httpx2.Response(429, headers={"retry-after": "7"})
        return ok({"id": "z"})

    c, clock = make(handler, rpm=6000)
    assert c.post("x/", json={}) == {"id": "z"}
    assert len(calls) == 3
    assert 7.0 in clock.sleeps


def test_429_without_retry_after_backs_off_and_exhausts():
    c, clock = make(lambda r: httpx2.Response(429))
    with pytest.raises(http.ApiError, match="429"):
        c.get("x/")
    assert clock.sleeps[:2] == [1.0, 2.0]


def test_connect_error_exhausts():
    def handler(req):
        raise httpx2.ConnectError("no", request=req)

    c, _ = make(handler)
    with pytest.raises(http.ApiError, match="ConnectError"):
        c.post("x/", json={})


def test_client_error_and_backoff_cap():
    c, _ = make(lambda r: httpx2.Response(404, text="nope"))
    with pytest.raises(http.ApiError, match="404"):
        c.get("x/")
    assert c._backoff(20) == http.BACKOFF_CAP


# --- redirects, urls, download ---


def test_redirect_refused():
    calls = []

    def handler(req):
        calls.append(req.url)
        return httpx2.Response(302, headers={"location": "https://evil.test/"})

    c, _ = make(handler)
    with pytest.raises(http.ApiError, match="redirect refused"):
        c.get("x/")
    assert len(calls) == 1


def test_absolute_path_and_auth_header():
    seen = []

    def handler(req):
        seen.append((req.url.path, req.headers["x-api-key"]))
        return ok({})

    c, _ = make(handler)
    c.get("/api/v1/users/me/")
    assert seen == [("/api/v1/users/me/", KEY)]


def test_download_sends_key_only_to_own_host():
    seen = []

    def handler(req):
        seen.append((req.url.host, req.headers.get("x-api-key")))
        return httpx2.Response(200, content=b"bytes")

    c, _ = make(handler)
    assert c.download(f"{BASE}/a") == b"bytes"
    assert c.download("https://bucket.example.test/a?sig=1") == b"bytes"
    assert seen == [("plane.example.test", KEY), ("bucket.example.test", None)]
    with pytest.raises(http.ApiError, match="https"):
        c.download("http://plane.example.test/a")


# --- keys ---


def test_construction_refusals():
    with pytest.raises(ValueError, match="https"):
        http.ReadClient("http://x.test", "ws", [KEY])
    with pytest.raises(ValueError, match="key"):
        http.ReadClient(BASE, "ws", ["", ""])


def test_key_rotation_prefers_key_with_budget():
    used = []

    def handler(req):
        used.append(req.headers["x-api-key"])
        return (
            ok({}, **{"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1060"})
            if (len(used) == 1)
            else ok({})
        )

    c, clock = make(handler, keys=(KEY, KEY2), rpm=6000)
    c.get("a/")
    c.get("a/")
    c.get("a/")
    assert used[0] == KEY and used[1] == KEY2 and used[2] == KEY2
    assert max(clock.sleeps) < 0.1  # never waits for the exhausted key


def test_keys_not_in_repr_or_errors():
    c, _ = make(lambda r: httpx2.Response(500), keys=(KEY, KEY2))
    for text in (repr(c), str(c)):
        assert KEY not in text and KEY2 not in text
    with pytest.raises(http.ApiError) as err:
        c.get("x/")
    assert KEY not in str(err.value) and KEY not in repr(err.value)
    assert err.value.__cause__ is None


def test_transport_error_message_hides_key():
    def handler(req):
        raise httpx2.ConnectError(f"fail with {req.headers['x-api-key']}", request=req)

    c, _ = make(handler)
    with pytest.raises(http.ApiError) as err:
        c.post("x/", json={})
    assert KEY not in str(err.value)
    assert err.value.__suppress_context__


# --- read-only ---


def test_read_client_has_no_write_methods_and_never_sends_one():
    sent = []
    c, _ = make(lambda r: sent.append(r) or ok({}), cls=http.ReadClient)
    for name in ("post", "patch", "delete", "put"):
        assert not hasattr(c, name)
        with pytest.raises(AttributeError):
            getattr(c, name)("x/")
    assert sent == []
    assert isinstance(make(lambda r: ok({}))[0], http.ReadClient)


# --- config ---

ENV = {
    "PLANE_CE_URL": "https://ce.example.test/",
    "PLANE_CE_WORKSPACE": "src",
    "PLANE_API_KEY": KEY,
    "PLANE_CLOUD_WORKSPACE": "dst",
    "PLANE_CLOUD_API_KEY": KEY2,
}


def test_config_loads_and_redacts():
    cfg = load_config({**ENV, "PLANE_CLOUD_API_KEY_2": "third-key"})
    assert cfg.ce_url == "https://ce.example.test"
    assert cfg.cloud_url == "https://api.plane.so"
    assert cfg.cloud_keys == (KEY2, "third-key")
    for text in (repr(cfg), str(cfg), cfg.redacted()):
        for k in (KEY, KEY2, "third-key"):
            assert k not in text
    assert "cloud_keys=2" in cfg.redacted()
    assert isinstance(cfg, MigrateConfig)
    with pytest.raises(Exception):
        cfg.ce_url = "x"


@pytest.mark.parametrize(
    "drop",
    [
        "PLANE_CE_URL",
        "PLANE_CE_WORKSPACE",
        "PLANE_API_KEY",
        "PLANE_CLOUD_WORKSPACE",
        "PLANE_CLOUD_API_KEY",
    ],
)
def test_config_missing_refused(drop):
    env = {k: v for k, v in ENV.items() if k != drop}
    with pytest.raises(ConfigError, match=drop):
        load_config(env)


def test_config_rejects_non_https_and_blank_slug():
    with pytest.raises(ConfigError, match="https"):
        load_config({**ENV, "PLANE_CE_URL": "http://ce.example.test"})
    with pytest.raises(ConfigError, match="https"):
        load_config({**ENV, "PLANE_CLOUD_URL": "ftp://x"})
    with pytest.raises(ConfigError, match="PLANE_CE_WORKSPACE"):
        load_config({**ENV, "PLANE_CE_WORKSPACE": "  "})


def test_config_partial_and_environ(monkeypatch):
    cfg = load_config({}, need_ce=False, need_cloud=False)
    assert cfg.ce_key == "" and cfg.cloud_keys == ()
    monkeypatch.setenv("PLANE_MIGRATION_DIR", "relative-data")
    assert str(load_config(need_ce=False, need_cloud=False).data_dir) == "relative-data"


# --- state ---


def test_state_roundtrip_permissions_and_gitignore(tmp_path):
    d = tmp_path / "data"
    s = State(d / "state.json")
    assert s.get("issue", "1") is None
    s.put("issue", "1", "c1")
    s.meta["note"] = "x"
    s.save()
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert stat.S_IMODE((d / "state.json").stat().st_mode) == 0o600
    assert (d / ".gitignore").read_text() == "*\n"
    s2 = State(d / "state.json")
    assert s2.get("issue", "1") == "c1"
    assert s2.items("issue") == {"1": "c1"} and s2.items("none") == {}
    assert s2.meta == {"note": "x"} and s2.counts() == {"issue": 1}
    assert [p.name for p in d.iterdir() if p.name.endswith(".tmp")] == []


def test_state_save_is_atomic_on_failure(tmp_path, monkeypatch):
    s = State(tmp_path / "state.json")
    s.put("a", "1", "x")
    before = (tmp_path / "state.json").read_text()

    def boom(*a):
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        s.put("a", "2", "y")
    assert (tmp_path / "state.json").read_text() == before
    assert json.loads(before)["ids"] == {"a": {"1": "x"}}
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


# --- cli ---


def test_cli_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PLANE_MIGRATION_DIR", str(tmp_path / "d"))
    assert cli.main(["status"]) == 0
    assert "no state" in capsys.readouterr().out
    State(tmp_path / "d" / "state.json").put("issue", "1", "c")
    assert cli.main(["status"]) == 0
    assert "issue: 1" in capsys.readouterr().out


@pytest.mark.parametrize("cmd", ["import"])
def test_cli_unimplemented_exits_2(cmd, capsys):
    assert cli.main([cmd]) == 2
    assert "not implemented" in capsys.readouterr().err


def test_cli_status_config_error(monkeypatch, capsys):
    def bad(**kw):
        raise ConfigError("PLANE_X is required")

    monkeypatch.setattr(cli, "load_config", bad)
    assert cli.main(["status"]) == 2
    assert "PLANE_X" in capsys.readouterr().err


# --- fix round 1 ---


def test_default_data_dir_is_checkout_state_dir(monkeypatch):
    from plane_toolchain.migrate import config as cfgmod

    monkeypatch.delenv("PLANE_MIGRATION_DIR", raising=False)
    d = load_config(need_ce=False, need_cloud=False).data_dir
    assert d.is_absolute()
    assert d.parts[-3:] == (".agent-state", "plane-toolchain", "migration")
    assert (d.parents[2] / "pyproject.toml").exists()
    assert d == cfgmod.DEFAULT_DATA_DIR


def test_no_keys_in_logs(caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    logging.getLogger().setLevel(logging.DEBUG)
    calls = []

    def handler(req):
        calls.append(1)
        n = len(calls)
        if n == 1:
            return httpx2.Response(429, headers={"retry-after": "1"})
        if n == 2:
            return httpx2.Response(503)
        if n == 3:
            raise httpx2.ReadTimeout("slow", request=req)
        return ok({"a": 1})

    for cls in (http.ReadClient, http.WriteClient):
        calls.clear()
        c, _ = make(handler, cls=cls, keys=(KEY, KEY2), rpm=6000)
        assert c.get("x/") == {"a": 1}
    w, _ = make(lambda r: ok({}), keys=(KEY, KEY2))
    w.post("x/", json={})
    assert KEY not in caplog.text and KEY2 not in caplog.text


def test_state_fsyncs_parent_dir(tmp_path, monkeypatch):
    synced = []
    real = os.fsync
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(os.fstat(fd).st_mode) or real(fd))
    State(tmp_path / "s.json").put("a", "1", "x")
    assert any(stat.S_ISDIR(m) for m in synced)


def test_state_dir_fsync_failure_tolerated(tmp_path, monkeypatch):
    from plane_toolchain.migrate import state as st

    real = os.fsync

    def fs(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("unsupported")
        real(fd)

    monkeypatch.setattr(os, "fsync", fs)
    State(tmp_path / "s.json").put("a", "1", "x")
    assert State(tmp_path / "s.json").get("a", "1") == "x"
    monkeypatch.undo()
    real_open = os.open

    def deny(path, flags, *a, **k):
        if flags == os.O_RDONLY:
            raise OSError("no")
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(os, "open", deny)
    st._fsync_dir(tmp_path)


@pytest.mark.parametrize("bad", ["a/b", "..", "", "a b", "x\ny"])
@pytest.mark.parametrize("var", ["PLANE_CE_WORKSPACE", "PLANE_CLOUD_WORKSPACE"])
def test_workspace_slug_restricted(var, bad):
    with pytest.raises(ValueError, match=var) as err:
        load_config({**ENV, var: bad})
    assert KEY not in str(err.value)


def test_workspace_slug_valid():
    cfg = load_config({**ENV, "PLANE_CE_WORKSPACE": "My_ws-1"})
    assert cfg.ce_workspace == "My_ws-1"


@pytest.mark.parametrize("bad", ["inf", "nan", "999999", "-inf"])
def test_retry_after_unreasonable_refused(bad):
    c, clock = make(lambda r: httpx2.Response(429, headers={"retry-after": bad}))
    with pytest.raises(http.ApiError, match="wait refused"):
        c.get("x/")
    assert clock.sleeps == []


def test_retry_after_valid_accepted():
    n = []

    def handler(req):
        n.append(1)
        return httpx2.Response(429, headers={"retry-after": "5"}) if len(n) == 1 else ok({})

    c, clock = make(handler)
    c.get("x/")
    assert 5.0 in clock.sleeps


@pytest.mark.parametrize("reset", ["inf", "nan", "99999999999"])
def test_ratelimit_reset_unreasonable_never_fails_a_2xx(reset):
    """A 2xx may already have applied a write: bad pacing headers must not turn it into an error."""
    c, clock = make(
        lambda r: ok({"done": 1}, **{"x-ratelimit-remaining": "0", "x-ratelimit-reset": reset})
    )
    assert c.get("x/") == {"done": 1}
    assert clock.sleeps == []  # the wait is deferred to the next acquire, never taken here


def test_limiter_observe_clamps_an_unreasonable_reset():
    clock = Clock()
    lim = http.Limiter(6000, clock.time, clock.sleep, clock.time)
    lim.observe({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "99999999999"})
    assert 0 < lim.wait_time() <= http.MAX_WAIT
    lim.observe({"x-ratelimit-remaining": "0", "x-ratelimit-reset": "nan"})
    assert lim.wait_time() <= http.MAX_WAIT


def test_duplicate_cloud_key_used_once():
    cfg = load_config({**ENV, "PLANE_CLOUD_API_KEY_2": KEY2})
    assert cfg.cloud_keys == (KEY2,)
    assert load_config({**ENV, "PLANE_CLOUD_API_KEY_2": ""}).cloud_keys == (KEY2,)


def test_api_error_status_and_body_not_in_message():
    c, _ = make(lambda r: httpx2.Response(404, text="BODY-MARKER"))
    with pytest.raises(http.ApiError) as ei:
        c.get("x/")
    assert ei.value.status == 404
    assert "BODY-MARKER" not in str(ei.value)
    assert str(ei.value).endswith("failed (404)")
    assert ei.value.body == "BODY-MARKER"
    assert http.ApiError("x").status is None


# --- firewall blocks ---


def test_html_403_is_a_firewall_block_json_403_is_not():
    waf = httpx2.Response(403, text="<!DOCTYPE html>", headers={"content-type": "text/html"})
    auth = httpx2.Response(403, json={"detail": "Given API token is not valid"})
    for resp, blocked in ((waf, True), (auth, False)):
        c, _ = make(lambda r, resp=resp: resp, rpm=6000)
        with pytest.raises(http.ApiError) as ei:
            c.patch("x/", json={"description_html": "<p>x</p>"})
        assert ei.value.status == 403 and ei.value.blocked is blocked
        assert "firewall" in str(ei.value) if blocked else "firewall" not in str(ei.value)


# --- stable pagination ---


def test_get_all_orders_work_items_by_sequence():
    seen = []

    def handler(req):
        seen.append(dict(req.url.params))
        return ok({"results": [{"id": "a"}], "next_page_results": False})

    c, _ = make(handler, rpm=6000)
    c.get_all("projects/p/work-items/")
    c.get_all("projects/p/archived-work-items/")
    c.get_all("projects/p/labels/")
    assert seen[0]["order_by"] == "sequence_id"
    assert seen[1]["order_by"] == "sequence_id"
    assert "order_by" not in seen[2]


def test_get_all_refuses_unstable_pages():
    pages = iter(
        [
            {"results": [{"id": "a"}, {"id": "b"}], "next_page_results": True, "next_cursor": "1"},
            {"results": [{"id": "b"}], "next_page_results": False},
        ]
    )
    c, _ = make(lambda r: ok(next(pages)), rpm=6000)
    with pytest.raises(http.ApiError, match="unstable"):
        c.get_all("projects/p/labels/")


# --- concurrent State writers and WAF-safe HTML ---


def test_state_concurrent_writers_merge(tmp_path):
    a = State(tmp_path / "state.json")
    b = State(tmp_path / "state.json")
    a.put("workitem", "ce-a", "cloud-a")
    b.put("workitem", "ce-b", "cloud-b")
    a.drop("workitem", "missing")
    fresh = State(tmp_path / "state.json")
    assert fresh.items("workitem") == {"ce-a": "cloud-a", "ce-b": "cloud-b"}
    # A writer also sees the other's mappings after its own write.
    assert a.get("workitem", "ce-b") == "cloud-b"


def test_state_drop_keeps_other_writers_mappings(tmp_path):
    a = State(tmp_path / "state.json")
    a.put("workitem", "x", "1")
    b = State(tmp_path / "state.json")
    a.put("workitem", "y", "2")
    b.drop("workitem", "x")
    assert State(tmp_path / "state.json").items("workitem") == {"y": "2"}


def test_waf_safe_escapes_system_paths_only():
    html = '<p>edit <code>/etc/hosts</code> and ../x; see <a href="https://a.b/c/">l</a></p>'
    out = http.waf_safe(html)
    assert "/etc/" not in out and "../" not in out
    assert "&#47;etc&#47;hosts" in out and "..&#47;x" in out
    assert 'href="https://a.b/c/"' in out


def test_write_client_escapes_html_fields_but_not_others():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return ok({"id": "z"})

    c, _ = make(handler, rpm=6000)
    c.patch("x/", json={"description_html": "<p>/etc/passwd</p>", "name": "/etc/"})
    assert seen["description_html"] == "<p>&#47;etc&#47;passwd</p>"
    assert seen["name"] == "/etc/"
