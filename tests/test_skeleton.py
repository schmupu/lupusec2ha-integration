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


def test_api_works_without_home_assistant() -> None:
    """Imported on its own, as a separate library would be."""
    code = (
        "import sys, api.client, api.snapshot; "
        "sys.exit(any(m.split('.')[0] == 'homeassistant' for m in sys.modules))"
    )

    subprocess.run([sys.executable, "-c", code], cwd=INTEGRATION, check=True)  # noqa: S603


def test_platforms_load_without_deprecation_warnings() -> None:
    """Home Assistant logs outdated entity names once, when the class is created."""
    load = (
        "import homeassistant.components.logger\n"
        "from importlib import import_module\n"
        "from custom_components.lupusec2ha import PLATFORMS\n"
        "for name in PLATFORMS:\n"
        "    import_module(f'custom_components.lupusec2ha.{name}')\n"
        "print(len(PLATFORMS))\n"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", load],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )
    assert result.returncode == 0, result.stderr
    assert int(result.stdout) > 0
    assert "deprecated" not in result.stderr
