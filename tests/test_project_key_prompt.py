"""The installer's optional encrypted-key prompt (PTC-199)."""

import json
import stat
from pathlib import Path

import pytest
from support_installer import load_installer

ROOT = Path(__file__).resolve().parents[1]
installer = load_installer()
KEY = "plane_api_PROMPTVALUE789"
SKIP_NOTE = "No Plane API key saved"

FAKES = {
    # Records argv; "encrypts" by prefixing ENC: so the file is not plaintext dotenv.
    "sops": """#!/bin/sh
printf '%s\\n' "$*" >>"$FAKE_DIR/sops-argv"
case "$1" in
encrypt) printf 'ENC:'; cat ;;
decrypt) head -c 4 "$6" | grep -q '^ENC:' || exit 1; tail -c +5 "$6" ;;
esac
""",
    "age-keygen": """#!/bin/sh
printf '%s\\n' "$*" >>"$FAKE_DIR/age-argv"
if [ "$1" = -o ]; then echo "# fake" >"$2"; echo "AGE-SECRET-KEY-FAKE" >>"$2"; exit 0; fi
cat >/dev/null
echo age1fakerecipient
""",
}


@pytest.fixture
def env(tmp_path, monkeypatch):
    fake = tmp_path / "fake"
    fake.mkdir()
    for name, body in FAKES.items():
        (fake / name).write_text(body)
        (fake / name).chmod(0o755)
    (tmp_path / "home").mkdir()
    for var in ("PLANE_API_KEY", "SOPS_AGE_KEY", "SOPS_AGE_KEY_FILE", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FAKE_DIR", str(fake))
    monkeypatch.setenv("PATH", f"{fake}:/usr/bin:/bin")
    target = tmp_path / "project"
    target.mkdir()
    return target, fake, tmp_path / "home"


def install(target, capsys, monkeypatch, *flags, tty=True, typed=KEY, answers=()):
    monkeypatch.setattr("sys.stdin.isatty", lambda: tty, raising=False)
    prompts = []
    monkeypatch.setitem(
        installer["offer_key"].__globals__,
        "getpass",
        type("G", (), {"getpass": staticmethod(lambda p="": prompts.append(p) or typed)}),
    )
    replies = iter(answers)
    monkeypatch.setitem(installer["offer_key"].__globals__, "input", lambda p="": next(replies))
    installer["main"](["apply", str(target), *flags])
    return prompts, capsys.readouterr()


def age_key(home):
    path = home / ".config/sops/age/keys.txt"
    path.parent.mkdir(parents=True)
    path.write_text("AGE-SECRET-KEY-X\n")


def test_tty_prompt_saves_an_encrypted_key_and_never_leaks_it(env, capsys, monkeypatch):
    target, fake, home = env
    age_key(home)
    prompts, out = install(target, capsys, monkeypatch)
    assert prompts == ["Paste your Plane API key (input hidden, Enter to skip): "]
    assert "Saved encrypted key to config/plane.enc.env" in out.out
    saved = target / "config/plane.enc.env"
    assert saved.read_text() == f"ENC:PLANE_API_KEY={KEY}\n"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    argv = (fake / "sops-argv").read_text()
    assert (
        "encrypt --age age1fakerecipient --input-type dotenv --output-type dotenv /dev/stdin"
        in argv
    )
    for text in (out.out, out.err, argv, (fake / "age-argv").read_text()):
        assert KEY not in text
    receipt = json.loads((target / ".plane/install.json").read_text())
    assert receipt["encrypted_key"] == "config/plane.enc.env"
    assert "*.enc.env" in (target / "config/.gitignore").read_text()


@pytest.mark.parametrize("case", ["unchanged", "rotated", "older receipt"])
def test_revert_deletes_only_the_key_file_it_created(env, capsys, monkeypatch, case):
    target, _, home = env
    age_key(home)
    install(target, capsys, monkeypatch)
    saved = target / "config/plane.enc.env"
    receipt_path = target / ".plane/install.json"
    if case == "rotated":
        saved.write_text("ENC:PLANE_API_KEY=rotated\n")
    elif case == "older receipt":
        receipt = json.loads(receipt_path.read_text())
        del receipt["encrypted_key_sha256"]
        receipt_path.write_text(json.dumps(receipt))
    before = saved.read_text()
    installer["revert"](target)
    out = capsys.readouterr().out
    assert saved.exists() == (case != "unchanged")
    assert ("Kept config/plane.enc.env" in out) == (case != "unchanged")
    if case != "unchanged":
        assert saved.read_text() == before
        assert "*.enc.env" in (target / "config/.gitignore").read_text()


def test_enter_skips_with_a_note(env, capsys, monkeypatch):
    target, _, home = env
    age_key(home)
    _, out = install(target, capsys, monkeypatch, typed="  ")
    assert SKIP_NOTE in out.out
    assert not (target / "config/plane.enc.env").exists()


@pytest.mark.parametrize("flags", [(), ("--no-key-prompt",)])
def test_without_a_terminal_or_with_the_flag_nothing_is_asked(env, capsys, monkeypatch, flags):
    target, _, home = env
    age_key(home)
    prompts, out = install(target, capsys, monkeypatch, *flags, tty=bool(flags))
    assert prompts == []
    assert SKIP_NOTE in out.out
    assert not (target / "config/plane.enc.env").exists()


def test_no_prompt_when_the_key_already_resolves(env, capsys, monkeypatch):
    target, _, _ = env
    monkeypatch.setenv("PLANE_API_KEY", "already_set1")
    prompts, out = install(target, capsys, monkeypatch)
    assert prompts == []
    assert SKIP_NOTE not in out.out


def test_invalid_key_is_refused(env, capsys, monkeypatch):
    target, _, home = env
    age_key(home)
    _, out = install(target, capsys, monkeypatch, typed="two words")
    assert "nothing saved" in out.out
    assert "two words" not in out.out
    assert not (target / "config/plane.enc.env").exists()


def test_missing_sops_skips_without_a_plaintext_fallback(env, capsys, monkeypatch):
    target, fake, home = env
    age_key(home)
    (fake / "sops").unlink()
    _, out = install(target, capsys, monkeypatch)
    assert "sops not found" in out.out
    assert "https://github.com/getsops/sops" in out.out
    assert not (target / "config/plane.enc.env").exists()
    assert not any(KEY in p.read_text() for p in target.rglob("*") if p.is_file())


@pytest.mark.parametrize("accept", [True, False])
def test_age_key_creation_is_offered_and_can_be_declined(env, capsys, monkeypatch, accept):
    target, _, home = env
    _, out = install(target, capsys, monkeypatch, answers=["y" if accept else ""])
    created = home / ".config/sops/age/keys.txt"
    assert created.exists() == accept
    assert (target / "config/plane.enc.env").exists() == accept
    if accept:
        assert stat.S_IMODE(created.stat().st_mode) == 0o600
    else:
        assert SKIP_NOTE in out.out


def test_no_age_key_and_no_age_keygen_skips(env, capsys, monkeypatch):
    target, fake, _ = env
    (fake / "age-keygen").unlink()
    _, out = install(target, capsys, monkeypatch)
    assert "no age-keygen" in out.out
    assert not (target / "config/plane.enc.env").exists()


def test_revert_removes_a_created_key_file_and_keeps_a_preexisting_one(env, capsys, monkeypatch):
    target, _, home = env
    age_key(home)
    install(target, capsys, monkeypatch)
    installer["revert"](target)
    assert not (target / "config/plane.enc.env").exists()
    (target / "config").mkdir(exist_ok=True)
    mine = target / "config/plane.enc.env"
    mine.write_text("ENC:PLANE_API_KEY=mine\n")
    install(target, capsys, monkeypatch)
    assert mine.read_text() == "ENC:PLANE_API_KEY=mine\n"
    installer["revert"](target)
    assert mine.read_text() == "ENC:PLANE_API_KEY=mine\n"


def test_recipient_comes_from_the_key_file_comment_without_age_keygen(env, capsys, monkeypatch):
    target, fake, home = env
    age_key(home)
    keys = home / ".config/sops/age/keys.txt"
    keys.write_text(
        "# created: x\n# public key: age1firstkey\nAGE-SECRET-KEY-A\n# public key: age1second\n"
    )
    (fake / "age-keygen").unlink()
    install(target, capsys, monkeypatch)
    assert "--age age1firstkey " in (fake / "sops-argv").read_text()


def test_recipient_comment_in_sops_age_key_text(env, monkeypatch):
    monkeypatch.setenv("SOPS_AGE_KEY", "# public key: age1fromenv\nAGE-SECRET-KEY-B\n")
    assert installer["age_recipient"]() == "age1fromenv"


def test_recipient_falls_back_to_age_keygen_and_fails_clearly(env, monkeypatch):
    _, fake, home = env
    age_key(home)
    assert installer["age_recipient"]() == "age1fakerecipient"
    (fake / "age-keygen").write_text("#!/bin/sh\nexit 1\n")
    with pytest.raises(ValueError, match="Could not derive an age recipient"):
        installer["age_recipient"]()


def test_a_linked_worktree_finds_the_main_checkouts_key_without_prompting(env, capsys, monkeypatch):
    import subprocess

    main, _, home = env
    git = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main", str(main)], check=True)  # noqa: S603
    (main / "config").mkdir()
    (main / "config/plane.enc.env").write_text(f"ENC:PLANE_API_KEY={KEY}\n")
    (main / "README.md").write_text("x\n")
    subprocess.run([*git, "-C", str(main), "add", "README.md"], check=True)  # noqa: S603
    subprocess.run([*git, "-C", str(main), "commit", "-q", "-m", "x"], check=True)  # noqa: S603
    linked = main.parent / "linked"
    subprocess.run([*git, "-C", str(main), "worktree", "add", "-q", str(linked)], check=True)  # noqa: S603
    age_key(home)
    prompts, out = install(linked, capsys, monkeypatch)
    assert prompts == []
    assert SKIP_NOTE not in out.out
