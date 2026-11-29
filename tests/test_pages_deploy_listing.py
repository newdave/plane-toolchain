"""Pages deploy: one docker ps listing policy, clearer refusals and the shared helpers."""

import subprocess
from pathlib import Path

import pytest
from plane_toolchain import pages_deploy, remote as remote_module
from support_pages_deploy import (
    BACKUP,
    DIGEST,
    LABEL,
    MUTATIONS,
    NOTE,
    deploy,
    hang_after,
    park_retired,
    prune,
    remote,
)
from support_pages_deploy import applied  # noqa: F401
from support_pages_deploy import host  # noqa: F401
from support_pages_deploy import interrupted  # noqa: F401

RETAINED_LISTING = (
    "ps",
    "-a",
    "--filter",
    "name=^api(-before-plane-toolchain-pages|-pages-(reverted|failed)-)",
    "--format",
    "{{.Names}}",
)
REVERTED_LISTING = ("ps", "-a", "--filter", "name=api-pages-reverted-", "--format", "{{.Names}}")


def test_prune_refuses_when_the_listing_fails_instead_of_reporting_nothing(host, monkeypatch):
    park_retired(host)
    host.fail.append(RETAINED_LISTING)
    with pytest.raises(ValueError, match=r"^Could not list containers \(docker ps failed\)"):
        remote("prune", host, monkeypatch)
    assert not [c for c in host.calls if c[0] in MUTATIONS]


def test_prune_propagates_a_listing_timeout(host, monkeypatch):
    park_retired(host)
    hang_after(host, ("ps",), RETAINED_LISTING)
    with pytest.raises(RuntimeError, match=r"^docker ps timed out after 300 s$"):
        remote("prune", host, monkeypatch)
    assert not [c for c in host.calls if c[0] in MUTATIONS]


def test_prune_in_process_listing_failure_is_not_nothing_to_prune(host):
    park_retired(host)
    host.fail.append(RETAINED_LISTING)
    with pytest.raises(ValueError, match="nothing pruned"):
        prune(host, confirm=True)


@pytest.mark.parametrize("operation", ["apply", "revert"])
def test_retained_listing_timeout_after_success_still_exits_zero(
    operation, host, applied, monkeypatch, capsys
):
    fake = host if operation == "apply" else applied
    trigger = ("start", "api")
    hang_after(fake, trigger, RETAINED_LISTING)
    remote(operation, fake, monkeypatch)  # a failure would raise: the remote exits non-zero
    out = capsys.readouterr().out
    assert out.startswith("Pages derived image applied" if operation == "apply" else "Original")
    assert "retained containers" not in out
    assert ("hung", *RETAINED_LISTING) in fake.calls


@pytest.mark.parametrize("operation", ["apply", "revert"])
def test_retained_listing_failure_after_success_still_exits_zero(
    operation, host, applied, monkeypatch, capsys
):
    fake = host if operation == "apply" else applied
    fake.fail.append(RETAINED_LISTING)
    remote(operation, fake, monkeypatch)
    assert "retained containers" not in capsys.readouterr().out
    assert not fake.fail  # the listing failed


def test_promotion_policy_tolerates_a_listing_timeout_like_a_failure(
    interrupted, monkeypatch, capsys
):
    hang_after(interrupted, ("ps",), REVERTED_LISTING)
    remote("revert", interrupted, monkeypatch)
    assert capsys.readouterr().out == NOTE + "Original API container restored\n"
    assert ("hung", *REVERTED_LISTING) in interrupted.calls
    assert interrupted.containers["api"]["running"]


def stopped_original(host):
    host.containers["api"]["running"] = False
    return host


@pytest.mark.parametrize("how", ["fail", "hang"])
def test_revert_warns_instead_of_saying_restored_when_the_listing_fails(
    how, host, monkeypatch, capsys
):
    stopped_original(host)
    if how == "fail":
        host.fail.append(REVERTED_LISTING)
    else:
        hang_after(host, ("ps",), REVERTED_LISTING)
    remote("revert", host, monkeypatch)
    out = capsys.readouterr().out
    assert "Warning: could not list containers" in out
    assert "already restored" not in out
    assert "stopped and its revert state could not be checked" in out
    assert not host.containers["api"]["running"]  # nothing was started on a guess
    assert not [c for c in host.calls if c[0] in MUTATIONS]


def test_revert_still_says_restored_for_a_stopped_original_with_a_clean_listing(
    host, monkeypatch, capsys
):
    stopped_original(host)
    remote("revert", host, monkeypatch)
    assert capsys.readouterr().out == "Original API container already restored\n"


def test_revert_refusal_names_the_backup_container_and_the_manual_step(applied):
    applied.containers["api"]["labels"] = {}
    with pytest.raises(ValueError, match="API changed; refusing rollback") as caught:
        deploy("revert", applied)
    assert BACKUP in str(caught.value) and "docker rm" in str(caught.value)


def test_apply_refuses_a_derived_container_without_a_rollback_container(host):
    host.containers["api"]["labels"] = {LABEL: "an-older-digest"}
    with pytest.raises(ValueError, match="run revert first"):
        deploy("apply", host)
    assert not [c for c in host.calls if c[0] in MUTATIONS | {"build"}]


def test_apply_still_derives_from_the_original_when_it_is_unlabelled(host):
    assert deploy("apply", host).startswith("Pages derived image applied")
    assert host.containers["api"]["labels"][LABEL] == DIGEST


def test_retained_names_escapes_the_container_name_in_the_filter():
    seen = []

    def docker(*args):
        seen.append(args)
        return b""

    assert pages_deploy.retained_names("my-api.v2+", docker) == []
    assert "name=^my\\-api\\.v2\\+(" in seen[0][3]


def test_container_names_lets_a_failed_listing_raise():
    def broken(*args):
        raise subprocess.CalledProcessError(1, ["docker", *args])

    with pytest.raises(subprocess.CalledProcessError):
        remote_module.container_names("api", broken)


def test_no_such_reads_docker_stderr_in_any_case():
    error = subprocess.CalledProcessError(1, ["docker"], stderr=b"Error: NO SUCH object: x")
    assert remote_module.no_such(error)
    assert not remote_module.no_such(subprocess.CalledProcessError(1, ["docker"], stderr=b"boom"))
    assert not remote_module.no_such(subprocess.CalledProcessError(1, ["docker"]))


@pytest.mark.parametrize("host_name", ["-oProxyCommand=x", "", None])
def test_validate_host_refuses_an_option_lookalike(host_name):
    with pytest.raises(ValueError, match="Invalid deployment destination"):
        remote_module.validate_host(host_name)


def test_validate_host_accepts_a_plain_destination():
    assert remote_module.validate_host("owner@host.example") == "owner@host.example"


def test_the_ssh_options_are_defined_once():
    root = Path(__file__).parents[1]
    sources = [*(root / "src").rglob("*.py"), *(root / "scripts").glob("*.py")]
    defining = [p.name for p in sources if "BatchMode=yes" in p.read_text()]
    assert defining == ["remote.py"]
