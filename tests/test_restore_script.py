"""scripts/restore_db.sh against a real PostgreSQL (the throwaway test server)."""

import gzip
import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy.engine import make_url

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "restore_db.sh"
LIVE = "rs_live"
SCRATCH = f"{LIVE}_restore_check"

TABLES = """
CREATE TABLE users (id int primary key, name text);
CREATE TABLE conversations (id int primary key);
CREATE TABLE messages (id int primary key, body text);
CREATE TABLE star_payments (id int primary key);
CREATE TABLE credit_transactions (id int primary key);
CREATE TABLE characters (id int primary key);
INSERT INTO users VALUES (1,'a'),(2,'b');
INSERT INTO messages VALUES (1,'hello'),(2,'world'),(3,'again');
"""


@pytest.fixture
def server():
    raw = os.environ.get("TEST_DATABASE_URL")
    if not raw:
        pytest.skip("TEST_DATABASE_URL is not set.")
    for tool in ("psql", "pg_dump"):
        if subprocess.run(["which", tool], capture_output=True).returncode:
            pytest.skip(f"{tool} is not installed.")
    url = make_url(raw)
    host = url.query.get("host") or url.host
    flags = []
    if host:
        flags += ["-h", str(host)]
    if url.port:
        flags += ["-p", str(url.port)]
    if url.username:
        flags += ["-U", url.username]
    env = {**os.environ, **({"PGPASSWORD": url.password} if url.password else {})}

    def psql(db, sql):
        r = subprocess.run(["psql", *flags, "-d", db, "-At", "-v", "ON_ERROR_STOP=1", "-c", sql],
                           env=env, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()

    def reset():
        for db in (LIVE, SCRATCH):
            psql("postgres", f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')
        psql("postgres", f'CREATE DATABASE "{LIVE}"')
        subprocess.run(["psql", *flags, "-d", LIVE, "-q", "-v", "ON_ERROR_STOP=1", "-c", TABLES],
                       env=env, check=True, capture_output=True)

    reset()
    yield SimpleServer(flags, env, psql)
    for db in (LIVE, SCRATCH):
        psql("postgres", f'DROP DATABASE IF EXISTS "{db}" WITH (FORCE)')


class SimpleServer:
    def __init__(self, flags, env, psql):
        self.flags, self.env, self.psql = flags, env, psql
        self.q = " ".join(flags)

    def dump(self, path: Path):
        out = subprocess.run(["pg_dump", *self.flags, LIVE], env=self.env, capture_output=True, check=True).stdout
        path.write_bytes(gzip.compress(out))

    def run(self, backup, *args, **extra):
        env = {
            **self.env, "DB_NAME": LIVE,
            "PSQL_COMMAND": f"psql {self.q}",
            "DUMP_COMMAND": f"pg_dump {self.q} {LIVE}",
            **extra,
        }
        return subprocess.run(["bash", str(SCRIPT), str(backup), *args], env=env, capture_output=True,
                              text=True, timeout=60, cwd=extra.get("CWD") or None)


def calls(tmp_path):
    f = tmp_path / "calls.log"
    return f.read_text().split() if f.exists() else []


def run_in(server, tmp_path, backup, *args, **extra):
    extra.setdefault("CWD", str(tmp_path))
    for name in ("stop", "start"):  # the commands are split into words, so redirections need a script
        script = tmp_path / f"{name}.sh"
        script.write_text(f"echo {name} >> {tmp_path}/calls.log\n")
        extra.setdefault(f"{name.upper()}_COMMAND", f"bash {script}")
    return server.run(backup, *args, **extra)


def test_test_mode_proves_the_backup_loads_and_touches_nothing_live(server, tmp_path):
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")  # live moved on after the backup

    r = run_in(server, tmp_path, backup)

    assert r.returncode == 0, r.stderr
    assert "RESTORE TEST PASSED" in r.stdout
    assert "users" in r.stdout and " 2" in r.stdout.split("users")[1].splitlines()[0]  # the BACKUP's 2 users
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "3"  # live untouched
    assert server.psql("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{SCRATCH}'") == "0"
    assert calls(tmp_path) == []  # services were not stopped


def test_bad_inputs_are_refused_before_anything_happens(server, tmp_path):
    missing = run_in(server, tmp_path, tmp_path / "nope.sql.gz")
    assert missing.returncode == 2

    corrupt = tmp_path / "c.sql.gz"
    corrupt.write_bytes(b"not gzip at all")
    assert run_in(server, tmp_path, corrupt).returncode == 1

    whole = tmp_path / "whole.sql.gz"
    server.dump(whole)
    cut = tmp_path / "cut.sql.gz"
    cut.write_bytes(whole.read_bytes()[:-20])  # a download or copy that stopped early
    assert run_in(server, tmp_path, cut, "--replace", "--yes").returncode == 1
    assert calls(tmp_path) == []  # refused before the services were stopped

    empty = tmp_path / "e.sql.gz"
    empty.write_bytes(gzip.compress(b""))
    assert run_in(server, tmp_path, empty).returncode == 1

    good = tmp_path / "g.sql.gz"
    server.dump(good)
    assert run_in(server, tmp_path, good, DB_NAME="bad name; drop").returncode == 2
    assert run_in(server, tmp_path, good, "--nonsense").returncode == 2
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "2"


def test_a_backup_that_will_not_load_fails_in_test_mode_and_cleans_up(server, tmp_path):
    broken = tmp_path / "x.sql.gz"
    broken.write_bytes(gzip.compress(b"CREATE TABLE t (id int);\nTHIS IS NOT SQL;\n"))

    r = run_in(server, tmp_path, broken)

    assert r.returncode != 0 and "PASSED" not in r.stdout
    assert server.psql("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{SCRATCH}'") == "0"


def test_replace_needs_an_explicit_yes(server, tmp_path):
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")

    r = run_in(server, tmp_path, backup, "--replace")

    assert r.returncode == 2 and "--yes" in r.stderr
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "3" and calls(tmp_path) == []


def test_replace_swaps_in_the_backup_after_saving_the_current_data(server, tmp_path):
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")
    server.psql(LIVE, "DELETE FROM messages WHERE id=1")

    r = run_in(server, tmp_path, backup, "--replace", "--yes")

    assert r.returncode == 0, r.stderr
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "2"      # the backup's data is back
    assert server.psql(LIVE, "SELECT count(*) FROM messages") == "3"
    assert calls(tmp_path) == ["stop", "start"]
    assert "reapply_deletions" in r.stdout and "smoke_test" in r.stdout

    (safety,) = tmp_path.glob("pre-restore-*.sql.gz")
    assert "newer" in gzip.open(safety, "rt").read()                   # the pre-restore state is saved
    assert oct(safety.stat().st_mode & 0o777) == "0o600"
    assert not list(tmp_path.glob("*.part"))


def test_a_failing_safety_dump_changes_nothing(server, tmp_path):
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")

    r = run_in(server, tmp_path, backup, "--replace", "--yes", DUMP_COMMAND="false")

    assert r.returncode != 0
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "3"
    assert calls(tmp_path) == [] and not list(tmp_path.glob("pre-restore-*"))


BROKEN_SQL = b"CREATE TABLE t (id int);\nTHIS IS NOT SQL;\n"


def test_a_backup_with_invalid_sql_is_refused_before_the_live_database_is_touched(server, tmp_path):
    broken = tmp_path / "x.sql.gz"
    broken.write_bytes(gzip.compress(BROKEN_SQL))
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")

    r = run_in(server, tmp_path, broken, "--replace", "--yes")

    assert r.returncode == 1 and "does not load" in r.stderr and "Nothing was changed" in r.stderr
    assert calls(tmp_path) == []                                        # the bot and panel were never stopped
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "3"       # live data is exactly as it was
    assert server.psql(LIVE, "SELECT to_regclass('t')") == ""
    assert not list(tmp_path.glob("pre-restore-*"))                     # not even a safety dump was needed
    assert server.psql("postgres", f"SELECT count(*) FROM pg_database WHERE datname='{SCRATCH}'") == "0"


def test_a_backup_that_loads_but_has_no_users_table_is_refused_too(server, tmp_path):
    odd = tmp_path / "odd.sql.gz"
    odd.write_bytes(gzip.compress(b"CREATE TABLE other (id int);\n"))

    r = run_in(server, tmp_path, odd, "--replace", "--yes")

    assert r.returncode == 1 and calls(tmp_path) == []
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "2"


def failing_live_loads(server, tmp_path, failures: int) -> str:
    """A psql wrapper that fails the first `failures` loads into the live database (real psql otherwise)."""
    wrapper = tmp_path / "psql_wrapper.sh"
    counter = tmp_path / "live_loads"
    wrapper.write_text(
        "#!/usr/bin/env bash\n"
        f'case " $* " in *" -d {LIVE} "*--single-transaction*)\n'
        f'  n=$(cat {counter} 2>/dev/null || echo 0); n=$((n+1)); echo $n > {counter}\n'
        f"  if [ $n -le {failures} ]; then cat > /dev/null; exit 1; fi;;\n"
        "esac\n"
        f'exec psql {server.q} "$@"\n'
    )
    return f"bash {wrapper}"


def test_if_the_live_load_fails_it_rolls_back_by_itself_and_restarts_the_services(server, tmp_path):
    """Verification passed but the load into the live database fails anyway (simulated, once)."""
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")

    r = run_in(server, tmp_path, backup, "--replace", "--yes", PSQL_COMMAND=failing_live_loads(server, tmp_path, 1))

    assert r.returncode == 1
    assert "ROLLED BACK" in r.stderr and "Nothing was lost" in r.stderr
    assert server.psql(LIVE, "SELECT count(*) FROM users") == "3"  # exactly the pre-restore state
    assert server.psql(LIVE, "SELECT name FROM users WHERE id=3") == "newer"
    assert calls(tmp_path) == ["stop", "start"]                    # and the bot is running again


def test_if_the_rollback_fails_too_the_report_is_clear_and_the_services_stay_off(server, tmp_path):
    backup = tmp_path / "b.sql.gz"
    server.dump(backup)
    server.psql(LIVE, "INSERT INTO users VALUES (3,'newer')")

    r = run_in(server, tmp_path, backup, "--replace", "--yes", PSQL_COMMAND=failing_live_loads(server, tmp_path, 99))

    assert r.returncode == 3
    assert "ROLLBACK FAILED TOO" in r.stderr and "STOPPED" in r.stderr
    (safety,) = tmp_path.glob("pre-restore-*.sql.gz")
    assert f"scripts/restore_db.sh {safety} --replace --yes" in r.stderr  # the exact command to run by hand
    assert "newer" in gzip.open(safety, "rt").read()                      # the data is safe in the dump
    assert calls(tmp_path) == ["stop"]                                    # never started on a broken database
