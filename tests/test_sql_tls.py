"""Encrypted connections to MySQL and PostgreSQL (Implementation/DataSource/SqlConnection.py).

A remote database (AWS RDS) is always reached over TLS, so the password and the
data never travel in plain text; a server on this computer keeps working as before."""
import pytest

from Implementation.DataSource import SqlConnection as sql

RDS = "db-example.abc123.us-east-1.rds.amazonaws.com"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.delenv("DB_SSL", raising=False)
    monkeypatch.delenv("DB_SSL_CA", raising=False)


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1", "LOCALHOST", "", None])
def test_local_server_needs_no_tls(host):
    assert sql.tls_mode(host) == "off"
    assert sql.mysql_tls_options(host) == {}
    assert sql.postgres_tls_options(host) == {}


def test_remote_server_is_always_encrypted():
    assert sql.tls_mode(RDS) == "require"
    assert sql.mysql_tls_options(RDS) == {"ssl": {"check_hostname": False}}
    assert sql.postgres_tls_options(RDS) == {"sslmode": "require"}


def test_certificate_bundle_turns_on_verification(monkeypatch, tmp_path):
    bundle = tmp_path / "global-bundle.pem"
    monkeypatch.setenv("DB_SSL_CA", str(bundle))
    assert sql.tls_mode(RDS) == "verify"
    assert sql.mysql_tls_options(RDS) == {"ssl": {"ca": str(bundle), "check_hostname": True}}
    assert sql.postgres_tls_options(RDS) == {"sslmode": "verify-full", "sslrootcert": str(bundle)}


def test_explicit_modes_win(monkeypatch):
    monkeypatch.setenv("DB_SSL", "require")
    assert sql.postgres_tls_options("localhost") == {"sslmode": "require"}
    monkeypatch.setenv("DB_SSL", "OFF")
    assert sql.mysql_tls_options(RDS) == {}


@pytest.mark.parametrize("value", ["yes", "true", "disable"])
def test_unknown_mode_is_rejected(monkeypatch, value):
    monkeypatch.setenv("DB_SSL", value)
    with pytest.raises(RuntimeError, match="DB_SSL must be one of"):
        sql.tls_mode(RDS)


def test_verify_without_bundle_is_rejected(monkeypatch):
    monkeypatch.setenv("DB_SSL", "verify")
    with pytest.raises(RuntimeError, match="DB_SSL_CA"):
        sql.tls_mode(RDS)


def test_factories_pass_the_tls_options_to_the_drivers(monkeypatch):
    seen = {}

    class FakeDriver:
        def __init__(self, name):
            self.name = name

        def connect(self, **kwargs):
            seen[self.name] = kwargs
            raise RuntimeError("no real server in tests")

    monkeypatch.setattr(sql, "_driver", lambda module, package: FakeDriver(module))
    monkeypatch.setenv("MYSQL_HOST", RDS)
    monkeypatch.setenv("PG_HOST", RDS)
    for factory in (sql.mysql_from_env, sql.postgres_from_env):
        db = factory()
        with pytest.raises(Exception):
            with db.transaction():
                pass
    assert seen["pymysql"]["ssl"] == {"check_hostname": False}
    assert seen["psycopg"]["sslmode"] == "require"
