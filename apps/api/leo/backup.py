"""Database backup and restore check.

    python -m leo.backup dump [--out ../../backups]
    python -m leo.backup restore-check <dump file>

A dump is a pg_dump custom-format archive plus a small JSON manifest with the schema
revision and row counts. The restore check loads the archive into a new, throwaway
database (never the live one), compares it with the manifest and drops it again.

Uses local pg_dump/pg_restore when their major version is at least the server's, and
otherwise runs them inside the compose `db` container (BACKUP_TOOL=local|docker|auto).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, make_url

from leo.db import normalize_url
from leo.models import utcnow

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUT = REPO_ROOT / "backups"


class BackupError(RuntimeError):
    pass


@dataclass
class RestoreReport:
    ok: bool
    database: str
    revision: str | None
    expected_revision: str | None
    mismatches: dict[str, tuple[int, int]] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "restored_into": self.database,
            "revision": self.revision,
            "expected_revision": self.expected_revision,
            "mismatches": {
                k: {"expected": e, "restored": r} for k, (e, r) in self.mismatches.items()
            },
        }


def _sa_url(database_url: str) -> URL:
    return make_url(normalize_url(database_url))


def _libpq_env(url: URL) -> dict[str, str]:
    """Connection settings for pg_* tools. The password goes in the environment, never argv."""
    env = dict(os.environ)
    env.update(
        {
            "PGHOST": url.host or "localhost",
            "PGPORT": str(url.port or 5432),
            "PGUSER": url.username or "",
            "PGDATABASE": url.database or "",
        }
    )
    if url.password:
        env["PGPASSWORD"] = str(url.password)
    return env


def snapshot(database_url: str) -> dict[str, Any]:
    """Schema revision and exact row counts for every application table."""
    engine = create_engine(normalize_url(database_url))
    try:
        with engine.connect() as conn:
            tables = sorted(inspect(conn).get_table_names())
            quote = conn.dialect.identifier_preparer.quote
            counts = {
                # Table names come from the catalog, quoted by the dialect.
                t: int(conn.execute(text(f"SELECT count(*) FROM {quote(t)}")).scalar() or 0)  # noqa: S608
                for t in tables
            }
            revision = (
                conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
                if "alembic_version" in tables
                else None
            )
            server = int(conn.execute(text("SHOW server_version_num")).scalar() or 0) // 10000
    finally:
        engine.dispose()
    return {"revision": revision, "counts": counts, "server_major": server}


def _local_major(tool: str) -> int | None:
    path = shutil.which(tool)
    if path is None:
        return None
    out = subprocess.run([path, "--version"], capture_output=True, text=True, check=False).stdout  # noqa: S603
    match = re.search(r"(\d+)(?:\.\d+)?", out)
    return int(match.group(1)) if match else None


def choose_tool(server_major: int) -> str:
    mode = os.environ.get("BACKUP_TOOL", "auto").lower()
    if mode in {"local", "docker"}:
        return mode
    local = _local_major("pg_dump")
    if local is not None and local >= server_major and _local_major("pg_restore") is not None:
        return "local"
    if shutil.which("docker"):
        return "docker"
    raise BackupError(
        f"No usable pg_dump: install PostgreSQL {server_major} client tools, or run with Docker."
    )


def _run(
    cmd: list[str], env: dict[str, str], stdin: Path | None = None, stdout: Path | None = None
) -> str | None:
    """Run a pg_* tool without a shell. Returns stderr text on failure, None on success."""
    with (
        stdin.open("rb") if stdin else open(os.devnull, "rb") as fin,
        stdout.open("wb") if stdout else open(os.devnull, "wb") as fout,
    ):
        # Fixed tool names and arguments built in this module; no shell is involved.
        proc = subprocess.run(  # noqa: S603
            cmd, env=env, stdin=fin, stdout=fout, stderr=subprocess.PIPE, check=False
        )
    if proc.returncode == 0:
        return None
    return proc.stderr.decode(errors="replace").strip()[:500] or f"exit {proc.returncode}"


def _docker(args: list[str], url: URL) -> list[str]:
    cmd = ["docker", "compose", "exec", "-T"]
    if url.password:
        cmd += ["-e", "PGPASSWORD"]
    return cmd + ["db", *args, "-U", url.username or "leo"]


def dump(database_url: str, out_dir: Path = DEFAULT_OUT, now: datetime | None = None) -> Path:
    url = _sa_url(database_url)
    meta = snapshot(database_url)
    tool = choose_tool(meta["server_major"])
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or utcnow()).strftime("%Y%m%dT%H%M%SZ")
    target = out_dir / f"leo-{url.database}-{stamp}.dump"
    env = _libpq_env(url)
    args = ["pg_dump", "--format=custom", "--no-owner", "--no-privileges"]
    if tool == "local":
        err = _run([*args, "--file", str(target)], env)
    else:
        err = _run([*_docker(args, url), url.database or "leo_dev"], env, stdout=target)
    if err is not None:
        target.unlink(missing_ok=True)
        raise BackupError(f"pg_dump failed ({tool}): {err}")
    manifest = {
        "created_at": (now or utcnow()).isoformat(),
        "database": url.database,
        "tool": tool,
        "revision": meta["revision"],
        "counts": meta["counts"],
        "bytes": target.stat().st_size,
    }
    target.with_suffix(".json").write_text(json.dumps(manifest, indent=2) + "\n")
    return target


def restore_check(dump_file: Path, admin_url: str, keep: bool = False) -> RestoreReport:
    """Restore into a new database, compare with the manifest, then drop it (unless keep)."""
    manifest_path = dump_file.with_suffix(".json")
    if not dump_file.is_file() or not manifest_path.is_file():
        raise BackupError(f"Need both {dump_file.name} and {manifest_path.name}")
    manifest = json.loads(manifest_path.read_text())
    admin = _sa_url(admin_url)
    name = f"leo_restore_{secrets.token_hex(5)}"
    target = admin.set(database=name)
    engine = create_engine(
        admin.render_as_string(hide_password=False), isolation_level="AUTOCOMMIT"
    )
    try:
        with engine.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))
            server = int(conn.execute(text("SHOW server_version_num")).scalar() or 0) // 10000
        tool = choose_tool(server)
        env = _libpq_env(target)
        args = ["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error"]
        if tool == "local":
            err = _run([*args, "--dbname", name, str(dump_file)], env)
        else:
            err = _run([*_docker(args, target), "--dbname", name], env, stdin=dump_file)
        if err is not None:
            raise BackupError(f"pg_restore failed ({tool}): {err}")
        restored = snapshot(target.render_as_string(hide_password=False))
        mismatches = {
            table: (expected, restored["counts"].get(table, -1))
            for table, expected in manifest["counts"].items()
            if restored["counts"].get(table, -1) != expected
        }
        ok = not mismatches and restored["revision"] == manifest["revision"]
        return RestoreReport(ok, name, restored["revision"], manifest["revision"], mismatches)
    finally:
        if not keep:
            with engine.connect() as conn:
                conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        engine.dispose()


def latest_dump(out_dir: Path = DEFAULT_OUT) -> Path:
    dumps = sorted(out_dir.glob("leo-*.dump"))
    if not dumps:
        raise BackupError(f"No dumps in {out_dir}; run `make backup` first")
    return dumps[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the database and prove it restores.")
    sub = parser.add_subparsers(dest="command", required=True)
    d = sub.add_parser("dump")
    d.add_argument("--out", type=Path, default=DEFAULT_OUT)
    r = sub.add_parser("restore-check")
    r.add_argument("file", type=Path, nargs="?")
    r.add_argument("--keep", action="store_true", help="keep the restored database for inspection")
    args = parser.parse_args()

    database_url = os.environ["DATABASE_URL"]
    try:
        if args.command == "dump":
            path = dump(database_url, args.out)
            print(f"Wrote {path} and {path.with_suffix('.json').name}")
        else:
            admin_url = os.environ.get("TEST_DATABASE_ADMIN_URL") or str(
                _sa_url(database_url).set(database="postgres").render_as_string(hide_password=False)
            )
            report = restore_check(args.file or latest_dump(), admin_url, keep=args.keep)
            print(json.dumps(report.as_dict(), indent=2))
            if not report.ok:
                raise SystemExit(1)
    except BackupError as exc:
        raise SystemExit(f"error: {exc}") from exc


if __name__ == "__main__":
    main()
