"""scripts/rds_public_access.py with fake AWS clients (no real AWS, no real database)."""
import subprocess

import pytest

from scripts import rds_public_access as rpa

ROOT = rpa.ROOT


def instance(ident, port, group="sg-1", params="default.mysql8.4"):
    return {"DBInstanceIdentifier": ident, "DBInstanceStatus": "available",
            "Endpoint": {"Address": f"{ident}.example.rds.amazonaws.com", "Port": port},
            "VpcSecurityGroups": [{"VpcSecurityGroupId": group}],
            "DBParameterGroups": [{"DBParameterGroupName": params, "ParameterApplyStatus": "in-sync"}]}


class FakeEC2:
    def __init__(self, permissions):
        self.permissions = permissions          # group id -> IpPermissions
        self.revoked, self.authorized = [], []

    def describe_security_groups(self, GroupIds):
        return {"SecurityGroups": [{"GroupId": g, "IpPermissions": self.permissions[g]} for g in GroupIds]}

    def revoke_security_group_ingress(self, GroupId, IpPermissions):
        self.revoked.append((GroupId, IpPermissions[0]["FromPort"], IpPermissions[0]["IpRanges"][0]["CidrIp"]))

    def authorize_security_group_ingress(self, GroupId, IpPermissions):
        self.authorized.append((GroupId, IpPermissions[0]["FromPort"], IpPermissions[0]["IpRanges"][0]))


def rule(port, *cidrs):
    return {"IpProtocol": "tcp", "FromPort": port, "ToPort": port, "IpRanges": [{"CidrIp": c} for c in cidrs]}


def test_public_rules_only_look_at_the_database_port():
    ec2 = FakeEC2({"sg-1": [rule(22, "0.0.0.0/0"), rule(3306, "203.0.113.7/32")]})
    assert rpa.public_rules(ec2, instance("db-finance", 3306)) == [("sg-1", 3306, False)]
    ec2.permissions["sg-1"].append(rule(3306, "0.0.0.0/0"))
    assert rpa.public_rules(ec2, instance("db-finance", 3306)) == [("sg-1", 3306, True)]


def test_open_adds_only_the_database_port_and_tags_it():
    ec2 = FakeEC2({})
    rpa.open_port(ec2, "sg-1", 5432)
    group, port, ip_range = ec2.authorized[0]
    assert (group, port, ip_range["CidrIp"]) == ("sg-1", 5432, "0.0.0.0/0")
    assert "rds_public_access.py" in ip_range["Description"]


def test_close_revokes_only_the_public_rule():
    ec2 = FakeEC2({})
    rpa.close_port(ec2, "sg-2", 3306)
    assert ec2.revoked == [("sg-2", 3306, "0.0.0.0/0")]


def test_vercel_env_swaps_admin_users_and_keeps_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(rpa, "ROOT", tmp_path)
    monkeypatch.setattr(rpa, "OUT_FILE", tmp_path / ".env.vercel")
    (tmp_path / ".env").write_text("# comment\nMYSQL_USER=admin\nMYSQL_PASSWORD=old-secret\n"
                                   "PG_USER=postgres\nPG_PASSWORD=old-pg\nAPI_URL=https://api.example\n",
                                   encoding="utf-8")
    rpa.write_vercel_env({"mysql": "new-mysql", "postgres": "new-pg"})
    text = (tmp_path / ".env.vercel").read_text(encoding="utf-8")
    assert "old-secret" not in text and "old-pg" not in text
    assert "MYSQL_USER=straw_app" in text and "MYSQL_PASSWORD=new-mysql" in text
    assert "PG_USER=straw_app" in text and "PG_PASSWORD=new-pg" in text
    assert "API_URL=https://api.example" in text and "DB_SSL=require" in text
    assert "SESSION_COOKIE_SECURE=1" in text


@pytest.mark.parametrize("name", [".env", ".env.vercel", ".env.local"])
def test_secret_env_files_are_ignored_by_git(name):
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=ROOT)
    assert result.returncode == 0


def test_env_example_is_still_committed():
    result = subprocess.run(["git", "check-ignore", "-q", "--no-index", ".env.example"], cwd=ROOT)
    assert result.returncode == 1


def test_database_name_is_validated():
    assert rpa.NAME_RE.match("finance_db")
    assert not rpa.NAME_RE.match("finance_db`; DROP DATABASE x; --")
