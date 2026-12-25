from unittest.mock import Mock, call

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.management.commands import maintain_local_erp


@pytest.fixture
def local_job(settings, monkeypatch):
    settings.SETTINGS_MODULE = "config.settings.dev"
    db = {"HOST": "localhost", "NAME": "erp", "USER": "erp_app"}
    monkeypatch.setattr(maintain_local_erp, "connection", Mock(settings_dict=db))
    commands = Mock()
    monkeypatch.setattr(maintain_local_erp, "call_command", commands)
    return db, commands


@pytest.mark.parametrize(
    ("field", "value"),
    [("HOST", "db.example.com"), ("NAME", "otra"), ("USER", "erp_owner"), ("env", "prod")],
)
def test_maintenance_refuses_other_databases(local_job, settings, field, value):
    db, commands = local_job
    if field == "env":
        settings.SETTINGS_MODULE = "config.settings.prod"
    else:
        db[field] = value
    with pytest.raises(CommandError):
        call_command("maintain_local_erp")
    commands.assert_not_called()


def test_maintenance_runs_both_commands_and_reports_errors(local_job):
    _, commands = local_job
    commands.side_effect = [None, CommandError("fallo de limpieza")]
    with pytest.raises(CommandError, match="fallo de limpieza"):
        call_command("maintain_local_erp")
    assert [item.args for item in commands.call_args_list] == [
        call("purge_expired_cache").args,
        call("flushexpiredtokens").args,
    ]
