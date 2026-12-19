"""Owner tasks that set Plane Actions variables and the secret run through gh only."""

import json
import runpy
from pathlib import Path

import pytest

import fake_gh

module = runpy.run_path(str(Path(__file__).parents[1] / "scripts/github_plane_config.py"))
main, REPO, RECEIPT = module["main"], module["REPO"], module["RECEIPT"]

KEY = "pk_secret_value_0123456789"
ENV = {
    "PLANE_MCP_URL": "https://plane.example.com/mcp",
    "PLANE_WORKSPACE": "example",
    "PLANE_PROJECT": "00000000-0000-4000-8000-000000000001",
    "PLANE_API_KEY": KEY,
}
REPOSITORY = "example/demo"


@pytest.fixture
def world(tmp_path, monkeypatch):
    state = tmp_path / "state"
    fake_gh.install(tmp_path / "bin", state)
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}:/usr/bin:/bin")
    monkeypatch.setenv("PLANE_API_KEY", KEY)
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    class World:
        pass

    world = World()
    world.checkout, world.state = checkout, state
    world.db = lambda: json.loads((state / "vars.json").read_text())
    world.calls = lambda: [
        json.loads(line) for line in (state / "calls.jsonl").read_text().splitlines()
    ]
    world.receipt = checkout / RECEIPT
    return world


def test_apply_sets_variables_and_secret_on_stdin(world, capsys):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    db = world.db()
    assert db["variables"] == {
        "PLANE_ENABLED": "true",
        "PLANE_MCP_URL": ENV["PLANE_MCP_URL"],
        "PLANE_WORKSPACE": "example",
        "PLANE_PROJECT": ENV["PLANE_PROJECT"],
    }
    assert db["secrets"] == ["PLANE_API_KEY"]
    assert db["secret_value_len"] == len(KEY)
    calls = world.calls()
    secret_call = next(c for c in calls if c["argv"][:2] == ["secret", "set"])
    assert secret_call["stdin"] == KEY
    assert all(KEY not in " ".join(c["argv"]) for c in calls)
    assert all(c["argv"][-2:] == ["-R", REPOSITORY] for c in calls)
    assert not any(c["env_has_key"] for c in calls)
    assert KEY not in capsys.readouterr().out


def test_apply_never_leaves_key_in_files_or_receipt(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    for path in world.checkout.rglob("*"):
        if path.is_file():
            assert KEY not in path.read_text()
    assert (world.receipt.parent / ".gitignore").read_text() == "*\n"
    assert oct(world.receipt.stat().st_mode & 0o777) == "0o600"


def test_apply_rejects_bad_settings_before_any_gh_call(world):
    for bad in ({"PLANE_PROJECT": "demo"}, {"PLANE_MCP_URL": "http://plane.example.com"}):
        with pytest.raises(ValueError):
            main(["apply", str(world.checkout), REPOSITORY], dict(ENV, **bad))
    with pytest.raises(ValueError):
        main(["apply", str(world.checkout), REPOSITORY], {})
    assert not (world.state / "calls.jsonl").exists()


def test_apply_refuses_existing_unowned_names(world):
    (world.state / "vars.json").write_text(
        json.dumps({"variables": {"PLANE_WORKSPACE": "mine"}, "secrets": []})
    )
    with pytest.raises(ValueError, match="PLANE_WORKSPACE already exists"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert not world.receipt.exists()
    (world.state / "vars.json").write_text(
        json.dumps({"variables": {}, "secrets": ["PLANE_API_KEY"]})
    )
    with pytest.raises(ValueError, match="secret already exists"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)


def test_apply_twice_is_idempotent(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert world.db()["secrets"] == ["PLANE_API_KEY"]
    assert set(world.db()["variables"]) == set(module["VARIABLES"])


def test_apply_refuses_another_repository_receipt(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    with pytest.raises(ValueError, match="another repository"):
        main(["apply", str(world.checkout), "example/other"], ENV)


def test_revert_removes_only_what_apply_set(world):
    (world.state / "vars.json").write_text(
        json.dumps({"variables": {"OTHER": "keep"}, "secrets": ["OTHER_SECRET"]})
    )
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    main(["revert", str(world.checkout)], {})
    assert world.db()["variables"] == {"OTHER": "keep"}
    assert world.db()["secrets"] == ["OTHER_SECRET"]
    assert not world.receipt.exists()


def test_revert_refuses_a_changed_variable(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    db = world.db()
    db["variables"]["PLANE_WORKSPACE"] = "edited"
    (world.state / "vars.json").write_text(json.dumps(db))
    with pytest.raises(ValueError, match="PLANE_WORKSPACE changed"):
        main(["revert", str(world.checkout)], {})
    assert world.receipt.exists()
    assert len(world.db()["variables"]) == 4


def test_revert_completes_after_interrupted_apply(world):
    fake_gh.install(world.state.parent / "bin", world.state, fail="secret")
    with pytest.raises(ValueError):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    fake_gh.install(world.state.parent / "bin", world.state)
    main(["revert", str(world.checkout)], {})
    assert world.db()["variables"] == {}
    assert not world.receipt.exists()


def test_revert_without_receipt_removes_nothing(world, capsys):
    main(["revert", str(world.checkout)], {})
    assert "nothing removed" in capsys.readouterr().out
    assert not (world.state / "calls.jsonl").exists()


def test_revert_rejects_a_mismatched_repository(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    with pytest.raises(ValueError, match="another repository"):
        main(["revert", str(world.checkout), "example/other"], {})


def test_check_reports_names_without_values(world, capsys):
    main(["check", REPOSITORY], {})
    assert "secret: missing" in capsys.readouterr().out
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    capsys.readouterr()
    main(["check", REPOSITORY], {})
    out = capsys.readouterr().out
    for name in module["VARIABLES"]:
        assert f"{name}: set" in out
    assert "secret: set" in out
    assert KEY not in out
    assert ENV["PLANE_WORKSPACE"] not in out
    assert ENV["PLANE_PROJECT"] not in out


def test_gh_failure_does_not_echo_output(world):
    fake_gh.install(world.state.parent / "bin", world.state, fail="list")
    with pytest.raises(ValueError, match=r"gh variable list failed \(exit 1\)"):
        main(["check", REPOSITORY], {})


def test_list_calls_use_devnull_stdin(world):
    main(["check", REPOSITORY], {})
    assert all(c["stdin"] == "" for c in world.calls())


@pytest.mark.parametrize(
    "value",
    [
        "example/demo",
        "ghe.example.com/example/demo",
        "ghe.example.com:8443/example/demo",
        "ghe.example.com:65535/example/demo",
        "a.b-c/d_e.f",
    ],
)
def test_repository_accepts(value):
    assert REPO.fullmatch(value)


@pytest.mark.parametrize(
    "value",
    [
        "-example/demo",
        "example/-demo",
        "--repo/x",
        "-h:8443/example/demo",
        "ghe.example.com:0/example/demo",
        "ghe.example.com:65536/example/demo",
        "ghe.example.com:99999/example/demo",
        "example",
        "example/demo/extra/more",
        "example/demo extra",
        "https://github.com/example/demo",
        "",
    ],
)
def test_repository_rejects(value, world):
    assert not REPO.fullmatch(value)
    with pytest.raises(ValueError):
        main(["check", value], {})


def test_enterprise_port_is_passed_through(world):
    main(["check", "ghe.example.com:8443/example/demo"], {})
    assert world.calls()[0]["argv"][-1] == "ghe.example.com:8443/example/demo"


@pytest.mark.parametrize(
    "receipt",
    [
        '{"repo": "example/demo", "variables": {"PLANE_ENABLED": "abc"}, "secret": true}',
        '{"repo": "example/demo", "variables": {"OTHER": "%s"}, "secret": true}' % ("a" * 64),
        '{"repo": "-x/y", "variables": {}, "secret": true}',
        '{"repo": "example/demo", "variables": {}, "secret": "yes"}',
        '{"repo": "example/demo", "variables": {}}',
        '{{"repo": "example/demo", "variables": {{"PLANE_ENABLED": "{}", "PLANE_ENABLED": "{}"}},'
        ' "secret": true}}'.format("a" * 64, "b" * 64),
        "[]",
        "not json",
    ],
)
def test_invalid_receipt_is_refused(world, receipt):
    world.receipt.parent.mkdir(parents=True)
    world.receipt.write_text(receipt)
    with pytest.raises(ValueError, match="Invalid receipt"):
        main(["revert", str(world.checkout)], {})
    with pytest.raises(ValueError, match="Invalid receipt"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)


def test_symlinked_receipt_directory_is_refused(world, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (world.checkout / ".agent-state").symlink_to(outside)
    with pytest.raises(ValueError, match="symlinked"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert not any(outside.iterdir())


def test_symlinked_gitignore_is_refused(world, tmp_path):
    outside = tmp_path / "victim"
    outside.write_text("keep\n")
    world.receipt.parent.mkdir(parents=True)
    (world.receipt.parent / ".gitignore").symlink_to(outside)
    with pytest.raises(ValueError, match="symlinked"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert outside.read_text() == "keep\n"
    assert not (world.state / "calls.jsonl").exists() or not any(
        c["argv"][:2] == ["secret", "set"] for c in world.calls()
    )


def test_reapply_refuses_a_variable_edited_after_apply(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    db = world.db()
    db["variables"]["PLANE_WORKSPACE"] = "edited"
    (world.state / "vars.json").write_text(json.dumps(db))
    with pytest.raises(ValueError, match="PLANE_WORKSPACE changed"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert world.db()["variables"]["PLANE_WORKSPACE"] == "edited"


def test_revert_leaves_the_gitignore(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    main(["revert", str(world.checkout)], {})
    assert (world.receipt.parent / ".gitignore").read_text() == "*\n"


def test_usage_errors(world):
    for argv in ([], ["apply"], ["apply", str(world.checkout)], ["check"], ["frob", "x"]):
        with pytest.raises(ValueError, match="Expected"):
            main(argv, {})


def rotate_secret(world):
    """Simulate the owner rotating the secret in GitHub after apply."""
    db = world.db()
    db["secret_times"]["PLANE_API_KEY"] = "rotated"
    (world.state / "vars.json").write_text(json.dumps(db))


def test_apply_records_the_secret_update_time_without_the_key(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    saved = json.loads(world.receipt.read_text())
    assert saved["secret_updated_at"] == world.db()["secret_times"]["PLANE_API_KEY"]
    assert KEY not in world.receipt.read_text()


def test_revert_keeps_a_secret_rotated_after_apply_unless_forced(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    rotate_secret(world)
    with pytest.raises(ValueError, match="secret changed since apply"):
        main(["revert", str(world.checkout)], {})
    assert world.db()["secrets"] == ["PLANE_API_KEY"]
    assert len(world.db()["variables"]) == 4
    assert world.receipt.exists()
    assert not any(c["argv"][:2] == ["secret", "delete"] for c in world.calls())
    main(["revert", str(world.checkout), "--force-secret"], {})
    assert world.db()["secrets"] == []
    assert not world.receipt.exists()


def test_reapply_refuses_to_overwrite_a_rotated_secret_unless_forced(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    rotate_secret(world)
    sets = lambda: [c for c in world.calls() if c["argv"][:2] == ["secret", "set"]]  # noqa: E731
    with pytest.raises(ValueError, match="refusing to overwrite"):
        main(["apply", str(world.checkout), REPOSITORY], ENV)
    assert len(sets()) == 1
    main(["apply", str(world.checkout), REPOSITORY, "--force-secret"], ENV)
    assert len(sets()) == 2
    assert json.loads(world.receipt.read_text())["secret_updated_at"] == "T2"  # noqa: S105 - a timestamp


def test_receipt_without_a_recorded_secret_time_is_not_deleted_without_the_flag(world):
    main(["apply", str(world.checkout), REPOSITORY], ENV)
    saved = json.loads(world.receipt.read_text())
    del saved["secret_updated_at"]
    world.receipt.write_text(json.dumps(saved))
    with pytest.raises(ValueError, match="never recorded"):
        main(["revert", str(world.checkout)], {})
    assert world.db()["secrets"] == ["PLANE_API_KEY"]
