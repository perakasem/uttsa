"""Repo grep guard (PRD §6.1 acceptance): no conversion vocabulary anywhere.

Fails the build on any hit for exchange / fx_rate / convert_currency / base_currency /
to_cad / to_thb outside the excluded paths. Includes a self-test proving detection fires.
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.currency

REPO_ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN = re.compile(
    r"exchange|fx_rate|convert_currency|base_currency|to_cad|to_thb", re.IGNORECASE
)

# `dist` and `build` are generated bundles: they inline third-party code (supabase-js's
# realtime socket says "exchange") and are gitignored. The guard is about our source.
EXCLUDED_DIRS = {
    ".git",
    ".venv",
    ".idea",
    "docs",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
}
# CLAUDE.md documents the prohibition itself and necessarily names the forbidden terms.
EXCLUDED_FILES = {Path(__file__).resolve(), REPO_ROOT / "CLAUDE.md"}

SCANNED_SUFFIXES = {".py", ".sql", ".toml", ".ts", ".tsx", ".js", ".jsx", ".md", ".yml", ".yaml"}


def scan(root: Path) -> list[tuple[Path, int, str]]:
    hits: list[tuple[Path, int, str]] = []
    for path in sorted(root.rglob("*")):
        if any(part in EXCLUDED_DIRS for part in path.relative_to(root).parts):
            continue
        if not path.is_file() or path.suffix not in SCANNED_SUFFIXES:
            continue
        if path.resolve() in EXCLUDED_FILES:
            continue
        for lineno, line in enumerate(path.read_text(errors="ignore").splitlines(), start=1):
            if FORBIDDEN.search(line):
                hits.append((path, lineno, line.strip()))
    return hits


def test_no_conversion_vocabulary() -> None:
    hits = scan(REPO_ROOT)
    assert not hits, "forbidden currency-conversion vocabulary found:\n" + "\n".join(
        f"{p.relative_to(REPO_ROOT)}:{n}: {line}" for p, n, line in hits
    )


def test_detection_fires_on_planted_term(tmp_path: Path) -> None:
    # Test the test: a planted exchange_rate in a scanned tree must be detected.
    planted = tmp_path / "planted.py"
    planted.write_text("exchange_rate = 25.5\n")
    hits = scan(tmp_path)
    assert hits == [(planted, 1, "exchange_rate = 25.5")]
