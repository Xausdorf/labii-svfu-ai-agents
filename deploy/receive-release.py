#!/usr/bin/python3 -I
"""Forced SSH command for the one production application, executed as ta-release."""

import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

import jwt


BASE = Path("/srv/teaching-assistant/cd")
BUILDS = BASE / "builds"
LIVE = BASE / "live"
HOST = "assistant.dimkolya.ru"
ISSUER = "https://token.actions.githubusercontent.com"
REPO = "Xausdorf/labii-svfu-ai-agents"
REQUIRED = {"requirements.txt", "deploy/grants.sql", "teaching_assistant/db.py",
            "teaching_assistant/web.py", "teaching_assistant/static/dist/index.html"}


def authorize(sha, digest, stream):
    token = stream.readline(16384)
    if not token.endswith(b"\n"):
        raise ValueError("Missing deployment identity")
    token = token.strip().decode("ascii")
    key = jwt.PyJWKClient(ISSUER + "/.well-known/jwks").get_signing_key_from_jwt(token)
    claims = jwt.decode(token, key.key, algorithms=["RS256"], issuer=ISSUER,
                        audience=f"https://{HOST}/deploy/{sha}/{digest}",
                        options={"require": ["exp", "iat", "nbf", "run_number"]})
    expected = {
        "repository_id": "1474576373", "repository": REPO, "ref": "refs/heads/main",
        "event_name": "workflow_run", "workflow_ref": REPO + "/.github/workflows/deploy.yml@refs/heads/main",
        "sha": sha, "workflow_sha": sha,
    }
    if any(claims.get(k) != v for k, v in expected.items()):
        raise ValueError("Unexpected GitHub workflow or revision")
    return int(claims["run_number"])


def read_archive(stream, output, digest):
    checksum = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        if output.tell() + len(chunk) > 64 * 1024 * 1024:
            raise ValueError("Release exceeds 64 MiB")
        checksum.update(chunk)
        output.write(chunk)
    if checksum.hexdigest() != digest:
        raise ValueError("Release digest mismatch")
    output.seek(0)


def unpack(archive, destination):
    required = REQUIRED.copy()
    size = 0
    with tarfile.open(fileobj=archive, mode="r|gz") as tar:
        for i, item in enumerate(tar):
            path = PurePosixPath(item.name)
            if path.is_absolute() or ".." in path.parts or not path.parts:
                raise ValueError("Invalid package path")
            allowed = path.parts[0] in ("teaching_assistant", "demo") or str(path) in ("requirements.txt", "deploy/grants.sql")
            if not allowed and not (str(path) == "deploy" and item.isdir()):
                raise ValueError("Unexpected file in release")
            if i > 12000 or item.size < 0 or (size := size + item.size) > 160 * 1024 * 1024:
                raise ValueError("Unpacked release exceeds limit")
            dest = destination.joinpath(*path.parts)
            if item.isdir():
                dest.mkdir(parents=True, exist_ok=True)
            elif item.isfile():
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as output:
                    shutil.copyfileobj(tar.extractfile(item), output)
                required.discard(str(path))
            else:
                raise ValueError("Only directories and regular files can be deployed")
    if required:
        raise ValueError("Release is incomplete")


def link(name, target):
    temp = BASE / (name + ".next")
    temp.unlink(missing_ok=True)
    temp.symlink_to(target)
    temp.replace(BASE / name)


def unit(action, name):
    subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/systemctl", action, name],
                   stdin=subprocess.DEVNULL, check=True, timeout=130)


def wait_for_app():
    for _ in range(15):
        connection = http.client.HTTPConnection("127.0.0.1", 18766, timeout=3)
        try:
            connection.request("GET", "/api/workspace", headers={"Host": HOST})
            response = connection.getresponse()
            if response.status == 200:
                state = json.load(response)
                if state.get("clockMode") == "live" and isinstance(state.get("courses"), list):
                    return
        except (OSError, http.client.HTTPException, ValueError):
            pass
        finally:
            connection.close()
        time.sleep(1)
    raise RuntimeError("Production workspace health check failed")


def publish(archive, sha, run):
    previous = LIVE.resolve(strict=True)
    highest = BASE / "highest-run"
    if highest.exists() and int(highest.read_text()) > run:
        print("Skipped outdated release")
        return
    if previous.parent == BUILDS and previous.name.split("-", 1)[0] == sha:
        wait_for_app()
        return
    pending = BASE / "highest-run.next"
    pending.write_text(str(run))
    pending.replace(highest)
    release = Path(tempfile.mkdtemp(prefix=sha + "-", dir=BUILDS))
    try:
        release.chmod(0o755)
        unpack(archive, release)
        subprocess.run(["/usr/bin/python3", "-m", "venv", release / ".venv"], check=True, timeout=90)
        subprocess.run([release / ".venv/bin/python", "-m", "pip", "--isolated", "install",
                        "--disable-pip-version-check", "--no-cache-dir", "--only-binary=:all:",
                        "-r", release / "requirements.txt"], cwd=release, check=True, timeout=240)
        unit("start", "teaching-assistant-backup.service")
        link("candidate", release)
        unit("start", "teaching-assistant-migrate.service")
        link("live", release)
        try:
            unit("restart", "teaching-assistant.service")
            wait_for_app()
        except BaseException:
            link("live", previous)
            unit("restart", "teaching-assistant.service")
            wait_for_app()
            raise
    finally:
        (BASE / "candidate").unlink(missing_ok=True)
        if LIVE.resolve() != release:
            shutil.rmtree(release)
    for old in BUILDS.iterdir():
        if old not in (release, previous) and old.is_dir() and not old.is_symlink():
            shutil.rmtree(old)
    print(f"Serving {sha}")


def main():
    match = re.fullmatch(r"deploy ([0-9a-f]{40}) ([0-9a-f]{64})", os.environ.get("SSH_ORIGINAL_COMMAND", ""))
    if not match:
        raise SystemExit("Expected a signed deployment")
    sha, digest = match.groups()
    os.umask(0o022)
    stream = sys.stdin.buffer
    run = authorize(sha, digest, stream)
    with tempfile.TemporaryFile(dir=BASE) as archive, (BASE / "deploy.lock").open("a") as lock:
        read_archive(stream, archive, digest)
        fcntl.flock(lock, fcntl.LOCK_EX)
        publish(archive, sha, run)


if __name__ == "__main__":
    main()
