"""Encrypted API key handling: creating, saving and checking the SOPS key file."""

import getpass
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .constants import RECEIPT
from .doctor import main_checkout
from .receipt import fingerprint, guard, read, write

KEY_FILE = "config/plane.enc.env"

KEY_PATTERN = re.compile(r"[A-Za-z0-9_.-]+")

KEY_NOTE = (
    "No Plane API key saved. Later, put PLANE_API_KEY in the environment of the process that "
    "starts Plane, or encrypt it with sops into config/plane.enc.env (docs/project-install.md)."
)

SOPS_URL = "https://github.com/getsops/sops"

SOPS_ARGS = ("--input-type", "dotenv", "--output-type", "dotenv")


def user_config():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def age_key_file():
    """The age key file plane.sh would use, or None. SOPS_AGE_KEY(_FILE) win."""
    if os.environ.get("SOPS_AGE_KEY"):
        return None
    given = os.environ.get("SOPS_AGE_KEY_FILE")
    if given:
        return Path(given) if Path(given).is_file() else None
    for path in (
        user_config() / "sops/age/keys.txt",
        Path.home() / "Library/Application Support/sops/age/keys.txt",
    ):
        if path.is_file():
            return path
    return None


def have_age_key():
    return bool(os.environ.get("SOPS_AGE_KEY")) or age_key_file() is not None


def sops_env():
    env = dict(os.environ)
    found = age_key_file()
    if found and not env.get("SOPS_AGE_KEY"):
        env["SOPS_AGE_KEY_FILE"] = str(found)
    return env


def decrypt_key(path):
    """PLANE_API_KEY held by an encrypted dotenv file, or None. Never prints it."""
    sops = shutil.which("sops")
    if not sops or not have_age_key():
        return None
    done = subprocess.run(  # noqa: S603
        [sops, "decrypt", *SOPS_ARGS, str(path)],
        capture_output=True,
        text=True,
        env=sops_env(),
        check=False,
    )
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        if line.startswith("PLANE_API_KEY=") and len(line) > len("PLANE_API_KEY="):
            return line.split("=", 1)[1]
    return None


def key_resolves(target):
    if os.environ.get("PLANE_API_KEY"):
        return True
    main = main_checkout(target)
    paths = [target / "config/plane.enc.env", target / ".plane/plane.enc.env"]
    if main:
        paths += [main / "config/plane.enc.env", main / ".plane/plane.enc.env"]
    paths.append(user_config() / "plane-toolchain/plane.enc.env")
    return any(p.is_file() and decrypt_key(p) for p in paths)


def create_age_key():
    path = user_config() / "sops/age/keys.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    done = subprocess.run(  # noqa: S603
        [shutil.which("age-keygen"), "-o", str(path)], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise ValueError("age-keygen failed; no key created")
    path.chmod(0o600)
    print(f"Created an age key at {path}")


def age_recipient():
    """Recipient from the first `# public key: age1...` line, else `age-keygen -y`."""
    env = os.environ.get("SOPS_AGE_KEY")
    found = age_key_file()
    text = env if env else (found.read_text() if found else "")
    match = re.search(r"^#\s*public key:\s*(age1[0-9a-z]+)\s*$", text, re.MULTILINE)
    if match:
        return match.group(1)
    keygen = shutil.which("age-keygen")
    done = (
        subprocess.run(  # noqa: S603
            [keygen, "-y"], input=text, capture_output=True, text=True, check=False
        )
        if keygen
        else None
    )
    out = done.stdout.strip().splitlines() if done and done.returncode == 0 else []
    if not out or not out[-1].startswith("age1"):
        raise ValueError("Could not derive an age recipient; no key saved")
    return out[-1]


def save_key(target, key):
    """Encrypt the key into config/plane.enc.env; True when the installer created the file."""
    sops = shutil.which("sops")
    if not sops:
        print(f"sops not found, so no key was saved. Install it from {SOPS_URL}. {KEY_NOTE}")
        return False
    if not have_age_key():
        if not shutil.which("age-keygen"):
            print(f"No age key and no age-keygen found, so no key was saved. {KEY_NOTE}")
            return False
        if input("No age key found. Create one now? [y/N] ").strip().lower() not in ("y", "yes"):
            print(KEY_NOTE)
            return False
        create_age_key()
    destination = guard(target, KEY_FILE)
    if destination.exists():
        print(f"{KEY_FILE} already exists; left unchanged. {KEY_NOTE}")
        return False
    done = subprocess.run(  # noqa: S603
        [
            sops,
            "encrypt",
            "--age",
            age_recipient(),
            *SOPS_ARGS,
            "/dev/stdin",
        ],
        input=f"PLANE_API_KEY={key}\n",
        capture_output=True,
        text=True,
        env=sops_env(),
        check=False,
    )
    if done.returncode != 0 or not done.stdout:
        raise ValueError("sops could not encrypt the key; nothing saved")
    write(destination, done.stdout, mode=0o600)
    destination.chmod(0o600)
    if decrypt_key(destination) != key:
        destination.unlink()
        raise ValueError("The encrypted key did not decrypt to the same value; nothing saved")
    print(f"Saved encrypted key to {KEY_FILE}")
    return True


def offer_key(target, interactive):
    """Optionally store the API key encrypted; never prompt without a terminal."""
    if key_resolves(target):
        return
    if not interactive:
        print(KEY_NOTE)
        return
    key = getpass.getpass("Paste your Plane API key (input hidden, Enter to skip): ").strip()
    if not key:
        print(KEY_NOTE)
        return
    if not KEY_PATTERN.fullmatch(key):
        print(f"The key has characters a Plane API key does not use; nothing saved. {KEY_NOTE}")
        return
    try:
        created = save_key(target, key)
    except ValueError as error:
        print(error)
        return
    if created:
        receipt_path = guard(target, RECEIPT)
        receipt = json.loads(receipt_path.read_text())
        receipt |= {
            "encrypted_key": KEY_FILE,
            "encrypted_key_sha256": fingerprint(read(guard(target, KEY_FILE))),
        }
        write(receipt_path, json.dumps(receipt, indent=2) + "\n")


def remove_created_key(target, receipt):
    """Delete the encrypted key only when it is still the file the installer created.

    A key replaced since then is the user's. Receipts from before the digest was recorded
    cannot tell, so those keep the file too."""
    if receipt.get("encrypted_key") != KEY_FILE:
        return
    path = guard(target, KEY_FILE)
    if not path.is_file() or path.is_symlink():
        return
    if fingerprint(read(path)) == receipt.get("encrypted_key_sha256"):
        path.unlink()
    else:
        print(f"Kept {KEY_FILE}: it is not known to be unchanged since installation")
