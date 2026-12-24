"""Checks for the integration skeleton."""

import ast
import json
from pathlib import Path
import subprocess
import sys

from custom_components.lupusec2ha.const import DOMAIN

ROOT = Path(__file__).parent.parent
INTEGRATION = ROOT / "custom_components" / "lupusec2ha"


def test_manifest_matches_domain() -> None:
    """The manifest names the domain of the integration."""
    manifest = json.loads((INTEGRATION / "manifest.json").read_text())

    assert manifest["domain"] == DOMAIN
    assert INTEGRATION.name == DOMAIN


def test_api_sources_do_not_import_home_assistant() -> None:
    """No module below api/ imports Home Assistant."""
    for path in (INTEGRATION / "api").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            assert not any(n.split(".")[0] == "homeassistant" for n in names), path


def test_importing_api_does_not_load_home_assistant() -> None:
    """The parent package must not pull in Home Assistant either."""
    code = (
        "import sys, custom_components.lupusec2ha.api; "
        "sys.exit(any(m.split('.')[0] == 'homeassistant' for m in sys.modules))"
    )

    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True)  # noqa: S603
