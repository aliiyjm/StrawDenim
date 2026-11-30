"""Open (or close) the two RDS databases to the internet for a hosted demo (e.g. Vercel),
with the protections that make it acceptable:

    python scripts/rds_public_access.py status          only reads
    python scripts/rds_public_access.py open            asks before changing anything
    python scripts/rds_public_access.py close           back to the previous rules
    (add --yes to skip the question)

open:
  1. Security groups: allows ONLY the database port (MySQL 3306 / PostgreSQL 5432)
     from any IP. Hosting platforms like Vercel have no fixed IP. The rule is
     tagged so `close` removes exactly it and keeps your own IP rule.
  2. TLS required on the server: MySQL require_secure_transport=1 and
     PostgreSQL rds.force_ssl=1 (a parameter group of our own; MySQL needs a
     reboot of about 2 minutes). Passwords never travel in plain text.
  3. A least-privilege user for the app on each database (straw_app):
     MySQL: SELECT, INSERT, UPDATE, DELETE, EXECUTE on finance_db only, REQUIRE SSL.
     PostgreSQL: CONNECT + SELECT, INSERT, UPDATE, DELETE on the tables,
     sequences and functions of the public schema. No DDL, no other databases.
     New random passwords every time `open` runs.
  4. Writes .env.vercel (in .gitignore): your .env with the app users instead of
     the admin users and DB_SSL=require. Import it in Vercel (Settings ->
     Environment Variables). Nothing secret is printed.

close removes the public rules only; TLS and the app users stay (they are harmless).

Uses the temporary Learner Lab credentials (~/.aws/credentials) and the admin users of
your .env (MYSQL_* / PG_*), always over TLS.
"""
import argparse
import os
import re
import secrets
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from View.MainViews.Utils.env_file import load_env_file, utf8_console  # noqa: E402

REGION = os.environ.get("AWS_DEFAULT_REGION", "us-east-1")
APP_USER = "straw_app"
RULE_TAG = "public-demo (rds_public_access.py)"     # description of the rules we add
ANYWHERE = "0.0.0.0/0"
TLS_PARAMS = {"mysql": ("require_secure_transport", "1"), "postgres": ("rds.force_ssl", "1")}
OUT_FILE = ROOT / ".env.vercel"
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def session():
    import boto3
    return boto3.session.Session(region_name=REGION)


def find_databases(rds):
    """[(kind, instance)] for MYSQL_HOST and PG_HOST of the .env."""
    wanted = {"mysql": os.environ.get("MYSQL_HOST", ""), "postgres": os.environ.get("PG_HOST", "")}
    found = []
    for page in rds.get_paginator("describe_db_instances").paginate():
        for db in page["DBInstances"]:
            host = db.get("Endpoint", {}).get("Address")
            for kind, wanted_host in wanted.items():
                if host and host == wanted_host:
                    found.append((kind, db))
    if not found:
        raise SystemExit("✗ No RDS instance matches MYSQL_HOST / PG_HOST of your .env.")
    return found


# ---------- 1. security groups ----------
def public_rules(ec2, db):
    """[(group_id, port, is_open)] for every security group of the instance."""
    port = db["Endpoint"]["Port"]
    out = []
    for ref in db["VpcSecurityGroups"]:
        group = ec2.describe_security_groups(GroupIds=[ref["VpcSecurityGroupId"]])["SecurityGroups"][0]
        is_open = any(p.get("FromPort") == port and any(r["CidrIp"] == ANYWHERE for r in p.get("IpRanges", []))
                      for p in group["IpPermissions"])
        out.append((group["GroupId"], port, is_open))
    return out


def open_port(ec2, group_id, port):
    ec2.authorize_security_group_ingress(GroupId=group_id, IpPermissions=[{
        "IpProtocol": "tcp", "FromPort": port, "ToPort": port,
        "IpRanges": [{"CidrIp": ANYWHERE, "Description": RULE_TAG}]}])


def close_port(ec2, group_id, port):
    ec2.revoke_security_group_ingress(GroupId=group_id, IpPermissions=[{
        "IpProtocol": "tcp", "FromPort": port, "ToPort": port, "IpRanges": [{"CidrIp": ANYWHERE}]}])


# ---------- 2. TLS on the server ----------
def current_group(rds, db):
    name = db["DBParameterGroups"][0]["DBParameterGroupName"]
    family = rds.describe_db_parameter_groups(DBParameterGroupName=name)["DBParameterGroups"][0]["DBParameterGroupFamily"]
    return name, family


def parameter_value(rds, group, param):
    for page in rds.get_paginator("describe_db_parameters").paginate(DBParameterGroupName=group):
        for p in page["Parameters"]:
            if p["ParameterName"] == param:
                return p.get("ParameterValue")
    return None


def tls_forced(rds, kind, db):
    group, _ = current_group(rds, db)
    param, value = TLS_PARAMS[kind]
    return parameter_value(rds, group, param) == value


def wait_ready(rds, ident, print_):
    print_(f"  waiting for {ident} ...")
    while True:
        db = rds.describe_db_instances(DBInstanceIdentifier=ident)["DBInstances"][0]
        if db["DBInstanceStatus"] == "available" and \
                db["DBParameterGroups"][0]["ParameterApplyStatus"] in ("in-sync", "pending-reboot"):
            return db
        time.sleep(15)


def force_tls(rds, kind, db, print_):
    """Own parameter group with the TLS parameter on; reboot when RDS asks for it."""
    ident = db["DBInstanceIdentifier"]
    param, value = TLS_PARAMS[kind]
    group, family = current_group(rds, db)
    if group.startswith("default."):                       # default groups cannot be changed
        own = f"straw-denim-{kind}-tls-{re.sub(r'[^a-z0-9]', '', family.lower())}"
        existing = rds.describe_db_parameter_groups()["DBParameterGroups"]
        if own not in {g["DBParameterGroupName"] for g in existing}:
            rds.create_db_parameter_group(DBParameterGroupName=own, DBParameterGroupFamily=family,
                                          Description="Straw Denim: encrypted connections required")
        group = own
    rds.modify_db_parameter_group(DBParameterGroupName=group, Parameters=[
        {"ParameterName": param, "ParameterValue": value, "ApplyMethod": "immediate"}])
    if db["DBParameterGroups"][0]["DBParameterGroupName"] != group:
        rds.modify_db_instance(DBInstanceIdentifier=ident, DBParameterGroupName=group, ApplyImmediately=True)
        time.sleep(10)
    db = wait_ready(rds, ident, print_)
    if db["DBParameterGroups"][0]["ParameterApplyStatus"] == "pending-reboot":
        print_(f"  rebooting {ident} to apply the parameter group (about 2-5 minutes)")
        rds.reboot_db_instance(DBInstanceIdentifier=ident)
        time.sleep(30)
        wait_ready(rds, ident, print_)


# ---------- 3. least-privilege app users ----------
def admin_connection(kind):
    from Implementation.DataSource.SqlConnection import mysql_tls_options, postgres_tls_options
    if kind == "mysql":
        import pymysql
        host = os.environ["MYSQL_HOST"]
        return pymysql.connect(host=host, port=int(os.environ.get("MYSQL_PORT", "3306")),
                               user=os.environ["MYSQL_USER"], password=os.environ["MYSQL_PASSWORD"],
                               autocommit=True, connect_timeout=10, **mysql_tls_options(host))
    import psycopg
    host = os.environ["PG_HOST"]
    return psycopg.connect(host=host, port=int(os.environ.get("PG_PORT", "5432")), user=os.environ["PG_USER"],
                           password=os.environ["PG_PASSWORD"], dbname=os.environ["PG_DATABASE"],
                           autocommit=True, connect_timeout=10, **postgres_tls_options(host))


def create_mysql_user(password):
    database = os.environ.get("MYSQL_DATABASE", "finance_db")
    if not NAME_RE.match(database):
        raise SystemExit("✗ MYSQL_DATABASE has unexpected characters.")
    with admin_connection("mysql") as conn, conn.cursor() as cur:
        # '%%' = the host wildcard '%' (a single % would be read as a parameter placeholder)
        cur.execute(f"CREATE USER IF NOT EXISTS '{APP_USER}'@'%%' IDENTIFIED BY %s REQUIRE SSL", (password,))
        cur.execute(f"ALTER USER '{APP_USER}'@'%%' IDENTIFIED BY %s REQUIRE SSL", (password,))
        cur.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE, EXECUTE ON `{database}`.* TO '{APP_USER}'@'%'")


def create_postgres_user(password):
    from psycopg import sql
    database = os.environ["PG_DATABASE"]
    user = sql.Identifier(APP_USER)
    with admin_connection("postgres") as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_USER,)).fetchone()
        verb = "ALTER" if exists else "CREATE"
        conn.execute(sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE")
                     .format(user, sql.Literal(password)))
        for statement in (
                "GRANT CONNECT ON DATABASE {db} TO {u}",
                "GRANT USAGE ON SCHEMA public TO {u}",
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {u}",
                "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {u}",
                "GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA public TO {u}"):
            conn.execute(sql.SQL(statement).format(db=sql.Identifier(database), u=user))


def check_app_login(kind, password):
    """The app user can log in over TLS and is refused without TLS."""
    if kind == "mysql":
        import pymysql
        base = dict(host=os.environ["MYSQL_HOST"], port=int(os.environ.get("MYSQL_PORT", "3306")), user=APP_USER,
                    password=password, database=os.environ.get("MYSQL_DATABASE", "finance_db"), connect_timeout=10)
        with pymysql.connect(**base, ssl={"check_hostname": False}) as conn, conn.cursor() as cur:
            cur.execute("SHOW STATUS LIKE 'Ssl_cipher'")
            encrypted = bool(cur.fetchone()[1])
        try:
            pymysql.connect(**base, ssl_disabled=True).close()
            plain_refused = False
        except pymysql.MySQLError:
            plain_refused = True
        return encrypted, plain_refused
    import psycopg
    base = dict(host=os.environ["PG_HOST"], port=int(os.environ.get("PG_PORT", "5432")), user=APP_USER,
                password=password, dbname=os.environ["PG_DATABASE"], connect_timeout=10)
    with psycopg.connect(**base, sslmode="require") as conn:
        encrypted = bool(conn.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()").fetchone()[0])
    try:
        psycopg.connect(**base, sslmode="disable").close()
        plain_refused = False
    except psycopg.OperationalError:
        plain_refused = True
    return encrypted, plain_refused


def write_vercel_env(passwords):
    """.env with the app users (values never printed)."""
    source = (ROOT / ".env").read_text(encoding="utf-8").splitlines()
    replace = {"MYSQL_USER": APP_USER, "MYSQL_PASSWORD": passwords["mysql"],
               "PG_USER": APP_USER, "PG_PASSWORD": passwords["postgres"], "DB_SSL": "require",
               "SESSION_COOKIE_SECURE": "1"}                  # the hosted site is HTTPS only
    lines, seen = [], set()
    for line in source:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in replace:
            lines.append(f"{key}={replace[key]}")
            seen.add(key)
        else:
            lines.append(line)
    lines += [f"{k}={v}" for k, v in replace.items() if k not in seen]
    header = ["# Settings for the hosted demo (Vercel). NEVER commit this file.",
              "# Database users here are the least-privilege app users created by scripts/rds_public_access.py."]
    OUT_FILE.write_text("\n".join(header + lines) + "\n", encoding="utf-8")


# ---------- commands ----------
def status(rds, ec2, dbs):
    for kind, db in dbs:
        print(f"{db['DBInstanceIdentifier']} ({kind}, port {db['Endpoint']['Port']}, {db['DBInstanceStatus']})")
        for group_id, port, is_open in public_rules(ec2, db):
            print(f"  {'! open to any IP' if is_open else '✓ not public'}  security group {group_id}")
        print(f"  {'✓' if tls_forced(rds, kind, db) else '! not'} TLS required by the server")


def main():
    utf8_console()
    load_env_file()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("status", "open", "close"))
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    args = parser.parse_args()
    s = session()
    rds, ec2 = s.client("rds"), s.client("ec2")
    dbs = find_databases(rds)
    if any(db["DBInstanceStatus"] != "available" for _, db in dbs):
        raise SystemExit("✗ Start both RDS instances first (status must be available).")
    if args.command == "status":
        status(rds, ec2, dbs)
        return
    if args.command == "close":
        for kind, db in dbs:
            for group_id, port, is_open in public_rules(ec2, db):
                if is_open:
                    close_port(ec2, group_id, port)
                    print(f"✓ closed port {port} to the internet ({db['DBInstanceIdentifier']}, {group_id})")
        print("Done. Your own IP rule is unchanged.")
        return

    print("This will: open ONLY ports 3306/5432 to any IP, require TLS on both servers (MySQL reboots),\n"
          f"create/refresh the least-privilege user {APP_USER} and write .env.vercel.")
    if not args.yes and input("Continue? [y/N] ").strip().lower() != "y":
        raise SystemExit("Cancelled.")
    passwords = {}
    for kind, db in dbs:
        ident = db["DBInstanceIdentifier"]
        print(f"== {ident} ({kind})")
        if tls_forced(rds, kind, db):
            print("  ✓ TLS already required")
        else:
            force_tls(rds, kind, db, print)
            print("  ✓ TLS required by the server")
        passwords[kind] = secrets.token_urlsafe(24)
        (create_mysql_user if kind == "mysql" else create_postgres_user)(passwords[kind])
        print(f"  ✓ user {APP_USER} with least privileges (new random password)")
        encrypted, refused = check_app_login(kind, passwords[kind])
        print(f"  {'✓' if encrypted else '✗'} app login works over TLS")
        print(f"  {'✓' if refused else '✗'} a connection without TLS is refused")
        for group_id, port, is_open in public_rules(ec2, db):
            if not is_open:
                open_port(ec2, group_id, port)
            print(f"  ✓ port {port} open to any IP ({group_id})")
    write_vercel_env(passwords)
    print(f"✓ wrote {OUT_FILE.name} (git ignores it). Close the access later with:"
          "  python scripts/rds_public_access.py close")


if __name__ == "__main__":
    main()
