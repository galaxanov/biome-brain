from arma4_biome_engine import __version__
from arma4_biome_engine.cli import main


def test_version_is_set():
    assert __version__


def test_cli_runs():
    assert main([]) == 0
