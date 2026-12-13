"""Coverage for the changed-area test choice (`scripts/test_changed.py`)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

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
        (["backend/src/policy_atlas/core/db.py"], {"all"}, set()),
        (["backend/src/policy_atlas/runtime/runner.py"], {"all"}, set()),
        (["backend/src/policy_atlas/model_routes.toml"], {"all"}, set()),
        (["backend/alembic/versions/abc_new.py"], {"all"}, set()),
        (["backend/tests/options_scoping/conftest.py"], {"all"}, set()),
        (["backend/tests/helpers.py"], {"all"}, set()),
        (["backend/tests/api/org_support.py"], {"all"}, set()),
        (["backend/pyproject.toml"], {"all"}, set()),
        (["backend/Dockerfile"], {"all"}, set()),
        (["scripts/test_areas.tsv"], {"all"}, set()),
        (["README.md"], {"all"}, set()),
        # One fail-safe path among narrow ones runs everything.
        (["backend/src/policy_atlas/api/app.py", "backend/src/policy_atlas/core/db.py"], {"all"},
         set()),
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
