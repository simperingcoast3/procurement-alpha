import os
import uuid

import psycopg
import pytest

from pa import db

ADMIN = os.environ.get("PA_TEST_ADMIN_URL", "postgresql://pa:pa@localhost:5432/postgres")


@pytest.fixture()
def conn():
    name = "pa_test_" + uuid.uuid4().hex[:8]
    with psycopg.connect(ADMIN, autocommit=True) as a:
        a.execute(f"create database {name}")
    c = db.connect(ADMIN.rsplit("/", 1)[0] + "/" + name)
    db.migrate(c)
    yield c
    c.close()
    with psycopg.connect(ADMIN, autocommit=True) as a:
        a.execute(f"drop database {name} with (force)")
