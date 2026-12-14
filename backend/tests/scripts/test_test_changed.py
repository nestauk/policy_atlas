"""Coverage for the changed-area test choice (`scripts/test_changed.py`)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "test_changed.py"

_TABLE = """# a comment
scripts/okf_validate.py\tbackend:tests/scripts/test_okf_validate.py
backend/src/policy_atlas/model_routes.toml\tinfra
docs/runbooks/*\tinfra
docs/*\tnone
backend/*\tbackend
"""

_DIRS = {"tests/api", "tests/core", "tests/options_scoping", "tests/runtime", "tests/scripts"}

_IMPORTERS = {
    "backend/tests/runtime/step_checks.py": {"tests/options_scoping", "tests/api"},
    "backend/tests/api/org_support.py": {"all"},
}


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scripts_test_changed", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Its dataclass looks its own module up by name.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("changed", "tests", "other_suites"),
    [
        # A source area runs its own test folder.
        (["backend/src/policy_atlas/options_scoping/assess/page.py"], {"tests/options_scoping"},
         set()),
        # A test helper runs its folder and every folder that imports it.
        (["backend/tests/runtime/step_checks.py"],
         {"tests/runtime", "tests/options_scoping", "tests/api"}, set()),
        # A script runs the backend tests the table names.
        (["scripts/okf_validate.py"], {"tests/scripts/test_okf_validate.py"}, set()),
        # A doc no test reads runs nothing; one the infra tests read is reported.
        (["docs/specs/x.md", "docs/runbooks/alarms.md"], set(), {"infra"}),
        # Fail safe: shared code, the migrations, a conftest, a shared helper, an unlisted path.
        # The whole suite also names the touched folder: its slow tests run by default.
        (["backend/src/policy_atlas/core/db.py"], {"all", "tests/core"}, set()),
        (["backend/src/policy_atlas/runtime/runner.py"], {"all", "tests/runtime"}, set()),
        (["backend/src/policy_atlas/model_routes.toml"], {"all"}, set()),
        (["backend/alembic/versions/abc_new.py"], {"all"}, set()),
        (["backend/tests/options_scoping/conftest.py"], {"all", "tests/options_scoping"},
         set()),
        (["backend/tests/helpers.py"], {"all"}, set()),
        (["backend/tests/api/org_support.py"], {"all", "tests/api"}, set()),
        (["backend/pyproject.toml"], {"all"}, set()),
        (["backend/Dockerfile"], {"all"}, set()),
        (["scripts/test_areas.tsv"], {"all"}, set()),
        (["README.md"], {"all"}, set()),
        # One fail-safe path among narrow ones runs everything.
        (["backend/src/policy_atlas/api/app.py", "backend/src/policy_atlas/core/db.py"],
         {"all", "tests/api", "tests/core"}, set()),
    ],
)
def test_the_changed_paths_choose_their_tests(
    changed: list[str], tests: set[str], other_suites: set[str]
) -> None:
    module = _load()
    choice = module.choose(changed, module.read_table(_TABLE), _IMPORTERS, _DIRS)
    assert choice.tests == tests
    assert choice.other_suites == other_suites
    assert [line.split(":")[0] for line in choice.reasons] == sorted(changed)


@pytest.mark.parametrize(
    ("changed", "needed"),
    [
        (["infra/infra/monitoring.py", "docs/runbooks/alarms.md"], set()),
        (["docs/adr/0001-x.md"], set()),
        (["frontend/src/views/RunStatusBar.tsx"], {"frontend"}),
        (["backend/src/policy_atlas/api/app.py"], {"backend"}),
        # A file outside a suite's folder that its tests read still needs the suite.
        (["scripts/cost_per_run.py"], {"backend"}),
        (["frontend/src/api/sseFrame.ts"], {"backend", "frontend"}),
        (["infra/infra/naming.py"], {"backend"}),
        # Fail safe: a path the table does not list needs every suite.
        (["infra/app.py", ".github/workflows/verify.yml"], {"backend", "frontend"}),
    ],
)
def test_the_changed_paths_name_the_whole_suites_ci_must_run(
    changed: list[str], needed: set[str]
) -> None:
    module = _load()
    # The table CI reads, not a sample: this is the skip rule as it ships.
    assert module.suites(changed, module.read_table(module.TABLE.read_text())) == needed


def _choose_with_shipped_tables(changed: list[str]) -> Any:
    module = _load()
    return module.choose(
        changed,
        module.read_table(module.TABLE.read_text()),
        _IMPORTERS,
        _DIRS | {"tests/evidence_search"},
        module.read_table(module.GUARDS.read_text()),
    )


def test_a_report_writer_prompt_change_selects_the_request_capture_test() -> None:
    path = "backend/src/policy_atlas/evidence_search/synthesis/section_prompt.py"
    choice = _choose_with_shipped_tables([path])
    assert "tests/core/test_request_capture.py" in choice.tests
    assert "tests/evidence_search" in choice.tests
    assert "prompt-guard" in choice.checks
    assert f"guard tests/core/test_request_capture.py: triggered by {path}" in choice.reasons


def test_a_docs_only_change_selects_no_guard() -> None:
    choice = _choose_with_shipped_tables(["docs/specs/x.md", "docs/adr/0001-x.md"])
    assert choice.tests == set()
    assert choice.checks == set()


def test_an_api_contract_change_runs_the_drift_check() -> None:
    choice = _choose_with_shipped_tables(["backend/src/policy_atlas/api/contract/runs.py"])
    assert "drift-check" in choice.checks


@pytest.mark.parametrize(("flags", "slow_left_out"), [([], False), (["--fast"], True)])
def test_a_one_area_change_runs_its_slow_tests_unless_fast(
    flags: list[str], slow_left_out: bool, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    module = _load()
    path = "backend/src/policy_atlas/options_scoping/assess/page.py"
    monkeypatch.setattr(module, "changed_paths", lambda base: [path])
    ran: list[list[str]] = []

    def run(step: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(step)
        return subprocess.CompletedProcess(step, 0)

    monkeypatch.setattr(module.subprocess, "run", run)
    monkeypatch.setattr(sys, "argv", ["test_changed.py", *flags])
    monkeypatch.setenv("TEST_DATABASE_URL", "postgresql+psycopg://x@localhost/x_test")
    assert module.main() == 0
    (pytest_step,) = [step for step in ran if "pytest" in step]
    assert "tests/options_scoping" in pytest_step
    assert ("not slow" in pytest_step) is slow_left_out
    assert ("fast only" in capsys.readouterr().out) is slow_left_out


@pytest.mark.parametrize("flags", [[], ["--fast"]])
def test_the_suites_output_is_the_same_two_lines_in_either_mode(
    flags: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load()
    paths = ["backend/src/policy_atlas/evidence_search/synthesis/section_prompt.py"]
    monkeypatch.setattr(module, "changed_paths", lambda base: paths)
    monkeypatch.setattr(sys, "argv", ["test_changed.py", "--suites", *flags])
    assert module.main() == 0
    assert capsys.readouterr().out == "backend=true\nfrontend=false\n"
