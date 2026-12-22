import tomllib
from pathlib import Path

from app.main import app
from verbatix_agents_mcp import __version__

ROOT = Path(__file__).parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def test_runtime_versions_match_pyproject():
    assert app.version == VERSION
    assert __version__ == VERSION
