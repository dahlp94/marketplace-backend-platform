"""Database checks executed inside a disposable container."""

import os
import sys
import time

import psycopg
import psycopg.pq as pq
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeout

from marketplace.core.config import Settings
from marketplace.core.database import (
    MAX_OVERFLOW,
    POOL_SIZE,
    POOL_TIMEOUT_SECONDS,
    create_database_engine,
    create_session_factory,
)


def redact(message: str) -> str:
    redacted = message
    for name in (
        "MARKETPLACE_DB_PASSWORD",
        "PROBE_ADMIN_PASSWORD",
        "PROBE_WRONG_PASSWORD",
    ):
        value = os.environ.get(name)
        if value:
            redacted = redacted.replace(value, "[redacted]")
    return redacted


def settings_from_env() -> Settings:
    return Settings(
        environment="test",
        db_host=os.environ["MARKETPLACE_DB_HOST"],
        db_port=int(os.environ["MARKETPLACE_DB_PORT"]),
        db_name=os.environ["MARKETPLACE_DB_NAME"],
        db_user=os.environ["MARKETPLACE_DB_USER"],
        db_password=os.environ["MARKETPLACE_DB_PASSWORD"],
        _env_file=None,
    )


def fail(message: str) -> None:
    print(redact(message), file=sys.stderr)
    raise SystemExit(1)


def check_driver() -> None:
    if pq.__impl__ != "binary":
        fail(f"expected the psycopg binary implementation, found {pq.__impl__}")
    print("RESULT impl binary")


def check_identity(engine) -> None:
    with engine.connect() as connection:
        if connection.scalar(text("SELECT 1")) != 1:
            fail("SELECT 1 did not return 1")
        user, database = connection.execute(
            text("SELECT current_user, current_database()")
        ).one()
        if user != "marketplace_app" or database != os.environ["MARKETPLACE_DB_NAME"]:
            fail("connected as an unexpected user or database")
        attributes = connection.execute(
            text(
                """
                SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole,
                       rolreplication, rolbypassrls
                FROM pg_roles
                WHERE rolname = current_user
                """
            )
        ).one()
        if tuple(attributes) != (True, False, False, False, False, False):
            fail("application role attributes do not match the required login")
        owns_database = connection.scalar(
            text(
                """
                SELECT datdba = (
                    SELECT oid FROM pg_roles WHERE rolname = current_user
                )
                FROM pg_database
                WHERE datname = current_database()
                """
            )
        )
        if owns_database:
            fail("application role owns the database")
    for statement in (
        "CREATE DATABASE probe_should_fail",
        "CREATE ROLE probe_should_fail",
    ):
        try:
            with engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as connection:
                connection.execute(text(statement))
        except Exception as exc:
            if "permission denied" not in str(exc).lower():
                fail(f"unexpected failure for {statement}: {type(exc).__name__}")
        else:
            fail(f"application role was allowed to run {statement}")
    try:
        with engine.connect() as connection:
            connection.execute(text("CREATE TABLE probe_should_fail (id integer)"))
            connection.commit()
    except Exception as exc:
        if "permission denied" not in str(exc).lower():
            fail(f"unexpected CREATE TABLE failure: {type(exc).__name__}")
    else:
        fail("application role was allowed to create a table")
    print("RESULT identity ok")


def check_transactions(engine) -> None:
    factory = create_session_factory(engine)
    with factory() as session:
        session.execute(
            text(
                "INSERT INTO integration_probe (id, note) VALUES (1, 'committed')"
            )
        )
        session.commit()
    with factory() as session:
        session.execute(
            text("INSERT INTO integration_probe (id, note) VALUES (2, 'rolled')")
        )
        session.rollback()
    session = factory()
    try:
        session.execute(
            text("INSERT INTO integration_probe (id, note) VALUES (3, 'open')")
        )
    finally:
        session.close()
    with factory() as session:
        rows = session.execute(
            text("SELECT id, note FROM integration_probe ORDER BY id")
        ).all()
    if rows != [(1, "committed")]:
        fail("transaction commit, rollback, or close did not behave as required")
    print("RESULT transactions ok")


def check_pool(engine) -> None:
    pids: list[int] = []
    for _ in range(2):
        with engine.connect() as connection:
            pids.append(connection.scalar(text("SELECT pg_backend_pid()")))
    if pids[0] != pids[1]:
        fail("the pool did not reuse the returned connection")

    with engine.connect() as connection:
        stale_pid = connection.scalar(text("SELECT pg_backend_pid()"))
    admin = psycopg.connect(
        host=os.environ["MARKETPLACE_DB_HOST"],
        port=int(os.environ["MARKETPLACE_DB_PORT"]),
        dbname=os.environ["MARKETPLACE_DB_NAME"],
        user=os.environ["PROBE_ADMIN_USER"],
        password=os.environ["PROBE_ADMIN_PASSWORD"],
        connect_timeout=5,
    )
    try:
        admin.execute("SELECT pg_terminate_backend(%s)", (stale_pid,))
        admin.commit()
    finally:
        admin.close()
    with engine.connect() as connection:
        if connection.scalar(text("SELECT 1")) != 1:
            fail("the pool did not recover after the stale connection was terminated")

    held = [engine.connect() for _ in range(POOL_SIZE + MAX_OVERFLOW)]
    started = time.monotonic()
    try:
        try:
            extra = engine.connect()
        except PoolTimeout:
            elapsed = time.monotonic() - started
            if elapsed < POOL_TIMEOUT_SECONDS - 2:
                fail("pool checkout failed before the configured timeout")
        else:
            extra.close()
            fail("pool checkout succeeded after the pool was exhausted")
    finally:
        for connection in held:
            connection.close()
    print("RESULT pool ok")


def check_reject() -> None:
    engine = create_database_engine(settings_from_env())
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        message = redact(str(exc)).lower()
        if "password authentication failed" not in message:
            fail(f"unexpected authentication error: {type(exc).__name__}")
        print("RESULT authentication-rejected")
        return
    finally:
        engine.dispose()
    fail("incorrect password was accepted")


def main() -> None:
    command = sys.argv[1]
    if command == "reject":
        check_reject()
        return
    if command not in {"identity", "transactions", "pool", "all"}:
        fail("unknown probe command")
    check_driver()
    engine = create_database_engine(settings_from_env())
    try:
        if command in {"identity", "all"}:
            check_identity(engine)
        if command in {"transactions", "all"}:
            check_transactions(engine)
        if command in {"pool", "all"}:
            check_pool(engine)
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")
