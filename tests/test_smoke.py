from biome_brain import __version__
from biome_brain.cli import main


def test_version_is_set():
    assert __version__


def test_cli_runs():
    assert main([]) == 0
