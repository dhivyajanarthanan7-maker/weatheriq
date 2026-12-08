"""The cross-module audit must pass on this project and must catch the failure that broke the worker image."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_compat  # noqa: E402


def test_project_is_internally_consistent(capsys):
    assert check_compat.main(ROOT) == 0, capsys.readouterr().out


def test_detects_missing_function_and_cycle(tmp_path, capsys):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg/__init__.py").write_text("")
    (tmp_path / "pkg/a.py").write_text("from pkg.b import missing_fn\nfrom pkg import b\n")
    (tmp_path / "pkg/b.py").write_text("from pkg import a\n\ndef present(): ...\n")
    (tmp_path / "requirements.txt").write_text("")
    assert check_compat.main(tmp_path) == 1
    out = capsys.readouterr().out
    assert "cannot import 'missing_fn'" in out and "[circular]" in out
