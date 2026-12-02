"""scripts/offsite_backup.sh with real rclone (a local folder is a valid rclone remote)."""

import gzip
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "offsite_backup.sh"
RCLONE = os.environ.get("RCLONE_BIN") or shutil.which("rclone")

pytestmark = pytest.mark.skipif(not RCLONE, reason="rclone is not installed (set RCLONE_BIN to test).")


def make(folder: Path, name: str, content=b"SELECT 1;", age_days=0):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(gzip.compress(content))
    t = time.time() - age_days * 86400
    os.utime(path, (t, t))
    return path


def run(tmp_path, remote=None, keep="30", rclone=None, args=None):
    env = {
        **os.environ, "RCLONE_COMMAND": rclone or RCLONE, "OFFSITE_KEEP_DAYS": keep,
        "RCLONE_CONFIG": str(tmp_path / "rclone.conf"),
    }
    if remote is not False:
        env["OFFSITE_REMOTE"] = str(remote or tmp_path / "remote")
    return subprocess.run(["bash", str(SCRIPT), *(args if args is not None else [str(tmp_path / "b")])],
                          env=env, capture_output=True, text=True, timeout=60)


def remote_files(tmp_path):
    return sorted(p.name for p in (tmp_path / "remote").glob("*"))


def test_the_newest_backup_is_uploaded_and_verified(tmp_path):
    make(tmp_path / "b", "peligrosa-20261127T030000Z.sql.gz")
    newest = make(tmp_path / "b", "peligrosa-20261128T030000Z.sql.gz", b"newest data")

    r = run(tmp_path)

    assert r.returncode == 0, r.stderr
    assert "verified" in r.stdout
    assert remote_files(tmp_path) == ["peligrosa-20261128T030000Z.sql.gz"]  # only the newest goes
    assert gzip.open(tmp_path / "remote" / newest.name).read() == b"newest data"


def test_old_remote_copies_are_deleted_only_after_a_good_upload_and_only_ours(tmp_path):
    remote = tmp_path / "remote"
    old = make(remote, "peligrosa-20260101T030000Z.sql.gz", age_days=60)
    recent = make(remote, "peligrosa-20261120T030000Z.sql.gz", age_days=5)
    other = make(remote, "notes.txt", age_days=90)
    pre = make(remote, "pre-restore-20260101T030000Z.sql.gz", age_days=90)
    make(tmp_path / "b", "peligrosa-20261128T030000Z.sql.gz")

    r = run(tmp_path, keep="30")

    assert r.returncode == 0, r.stderr
    assert not old.exists() and recent.exists()
    assert other.exists() and pre.exists()  # anything that is not a peligrosa-*.sql.gz backup is left alone
    assert (remote / "peligrosa-20261128T030000Z.sql.gz").exists()


def test_a_failed_upload_deletes_nothing(tmp_path):
    remote = tmp_path / "remote"
    old = make(remote, "peligrosa-20260101T030000Z.sql.gz", age_days=60)
    make(tmp_path / "b", "peligrosa-20261128T030000Z.sql.gz")
    fake = tmp_path / "broken_rclone"
    fake.write_text(f'#!/usr/bin/env bash\n[ "$1" = copyto ] && exit 1\nexec {RCLONE} "$@"\n')
    fake.chmod(0o755)

    r = run(tmp_path, keep="30", rclone=str(fake))

    assert r.returncode != 0 and old.exists()


def test_an_upload_that_does_not_match_in_size_deletes_nothing(tmp_path):
    remote = tmp_path / "remote"
    old = make(remote, "peligrosa-20260101T030000Z.sql.gz", age_days=60)
    make(tmp_path / "b", "peligrosa-20261128T030000Z.sql.gz")
    # copyto "succeeds" but writes a truncated file.
    fake = tmp_path / "lossy_rclone"
    fake.write_text(
        f'#!/usr/bin/env bash\nif [ "$1" = copyto ]; then head -c 10 "$2" > "$3"; exit 0; fi\nexec {RCLONE} "$@"\n'
    )
    fake.chmod(0o755)

    r = run(tmp_path, keep="30", rclone=str(fake))

    assert r.returncode == 1 and "Upload check failed" in r.stderr
    assert old.exists()


def test_a_damaged_empty_or_missing_backup_uploads_and_deletes_nothing(tmp_path):
    remote = tmp_path / "remote"
    old = make(remote, "peligrosa-20260101T030000Z.sql.gz", age_days=60)

    (tmp_path / "b").mkdir()
    assert run(tmp_path).returncode == 1  # no backup at all
    (tmp_path / "b" / "peligrosa-20261128T030000Z.sql.gz").write_bytes(b"not gzip")
    r = run(tmp_path)
    assert r.returncode == 1 and "damaged" in r.stderr

    assert old.exists() and remote_files(tmp_path) == ["peligrosa-20260101T030000Z.sql.gz"]


def test_settings_are_validated(tmp_path):
    make(tmp_path / "b", "peligrosa-20261128T030000Z.sql.gz")
    assert run(tmp_path, remote=False).returncode == 2
    assert run(tmp_path, keep="abc").returncode == 2
    assert run(tmp_path, keep="0").returncode == 2
    assert run(tmp_path, args=[str(tmp_path / "missing")]).returncode == 2
    assert not (tmp_path / "remote").exists()
