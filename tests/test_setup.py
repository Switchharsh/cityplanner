"""Checks that the project skeleton is wired together."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from metro.cli import COMMANDS, main

ROOT = Path(__file__).resolve().parents[1]


def test_config_parses_and_every_parameter_has_value_and_status() -> None:
    config: Any = yaml.safe_load((ROOT / "config" / "munich.yaml").read_text(encoding="utf-8"))
    parameters = config["parameters"]
    assert parameters, "no parameters defined"
    for name, entry in parameters.items():
        assert set(entry) == {"value", "status"}, name
        assert entry["status"] == "assumption", name


DONE = ("fetch", "build", "validate", "evaluate", "evolve", "compare", "export")
STUB_COMMANDS = tuple(c for c in COMMANDS if c not in DONE)


@pytest.mark.parametrize("command", STUB_COMMANDS)
def test_each_cli_subcommand_reports_not_implemented(
    command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command]) != 0
    assert "not implemented" in capsys.readouterr().err
