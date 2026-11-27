import os
from types import SimpleNamespace

import pytest

os.environ["APP_ENV"] = "test"
os.environ["SECRET_KEY"] = (
    "test-only-secret-key-do-not-use-in-production-123456789"
)
os.environ["DATABASE_URL"] = "sqlite:///./aledoc_stage2_test.db"
os.environ["EMAIL_BACKEND"] = "console"

from app.cli import add_hospital_member


def test_add_hospital_member_rejects_invalid_role_before_database_access():
    args = SimpleNamespace(role="superuser")

    with pytest.raises(SystemExit, match="Invalid hospital role"):
        add_hospital_member(args)
