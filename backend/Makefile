.PHONY: setup dev reset-test-db test test-fast test-changed typecheck lint build verify verify-fast okf-validate audit openapi

# Tests run against a dedicated database on the same local container, so committing
# tests can't pollute the dev DB. Override for a different host/DB.
TEST_DATABASE_URL ?= postgresql+psycopg://policy_atlas:policy_atlas@localhost:5432/policy_atlas_test

# Bare database name: last path segment, minus any `?sslmode=...` query string.
TEST_DB_NAME := $(firstword $(subst ?, ,$(notdir $(TEST_DATABASE_URL))))

# DB is the root Makefile's job (docker compose lives at repo root); this target
# only provisions the Python side.
setup:
	uv sync
	uv run alembic upgrade head

# Local dev API server. Loads
# backend/.env via `uv run --env-file` — the ONE place local env loading
# happens (settings stays pure os.environ so tests never inherit live keys). Requires the dev-issuer bootstrap
# (`uv run python -m policy_atlas.api.dev_issuer init --dir .dev-issuer`)
# so `OIDC_JWKS_PATH` names an existing file.
dev:
	uv run --env-file .env uvicorn policy_atlas.api.app:create_app --factory --reload --port 8000

# Every test run starts from an empty database. Most tests roll back, but the
# ones that exercise the real runner/API commit for real, and a crash mid-test
# strands those rows. Stranded rows are not merely untidy: the migration
# roundtrip tests downgrade the chain and re-add the OLD, narrower CHECK
# constraints, which Postgres validates against existing rows — so one orphaned
# `search_coverage_record` row with a post-widen `stop_condition` fails the
# downgrade and reds the whole suite for a reason nowhere near the test that
# leaked it. Dropping is the cheap fix: the full
# schema rebuilds from the migration chain in well under a second, and it means
# no test can ever inherit another run's state.
# `dropdb --force` is irreversible, so the target refuses to fire unless BOTH
# hold: the URL points at the local compose Postgres, and the database name ends
# in `_test`. A TEST_DATABASE_URL aimed at a remote host is left alone (you own
# that DB's cleanliness) rather than dropped locally or hard-failing the run;
# one aimed at the dev `policy_atlas` DB is refused outright. conftest's
# fail-closed check only runs once pytest starts — too late to save the data.
reset-test-db:
	@case "$(TEST_DATABASE_URL)" in \
		*@localhost:*|*@127.0.0.1:*) ;; \
		*) echo "reset-test-db: TEST_DATABASE_URL is not local — skipping reset"; exit 0 ;; \
	esac; \
	case "$(TEST_DB_NAME)" in \
		*_test) ;; \
		*) echo "reset-test-db: refusing to drop '$(TEST_DB_NAME)' — test DB names must end in _test"; exit 1 ;; \
	esac; \
	docker compose -f ../docker-compose.yml exec -T db \
		dropdb --force --if-exists -U policy_atlas $(TEST_DB_NAME); \
	docker compose -f ../docker-compose.yml exec -T db \
		dropdb --force --if-exists -U policy_atlas $(TEST_DB_NAME)_template; \
	docker compose -f ../docker-compose.yml exec -T db \
		createdb -U policy_atlas $(TEST_DB_NAME)
	@# The tests need the pgvector extension (vector search) in the fresh database.
	@docker compose -f ../docker-compose.yml exec -T db \
		psql -U policy_atlas -d $(TEST_DB_NAME) -X -c "CREATE EXTENSION IF NOT EXISTS vector"

# -n auto: one pytest-xdist worker per core, each on its own copy of the test database.
# tests/conftest.py migrates one template database (`<name>_template`) and copies it for
# each worker; dropping the template above makes every `make test` migrate it afresh.
test: reset-test-db
	DATABASE_URL="$(TEST_DATABASE_URL)" uv run pytest -n auto

# Inner-loop convenience: everything except the tests marked "slow" (1 second or more
# on CI, or an old migration's round trip; scripts/mark_slow_tests.py picks them).
# Full `make test` / `make verify` remain the gate.
test-fast: reset-test-db
	DATABASE_URL="$(TEST_DATABASE_URL)" uv run pytest -n auto -m "not slow"

# The gate for a commit between full gates: every test (slow ones too) of the areas this
# branch changed since BASE (default origin/dev, plus uncommitted and new files), the
# cross-cutting guards the change triggers (scripts/test_guards.tsv), then type check
# and lint. It prints what it chose and why. An unlisted or shared path runs the whole
# fast suite plus the slow tests of the folders it touched. FAST=1 leaves out the slow
# tests, for a quick check while working; before a pull request use the default mode or
# `make verify`. See scripts/test_changed.py and scripts/test_areas.tsv.
BASE ?= origin/dev
FAST ?=
test-changed:
	TEST_DATABASE_URL="$(TEST_DATABASE_URL)" python3 ../scripts/test_changed.py --base $(BASE) $(if $(FAST),--fast)

typecheck:
	uv run mypy src tests

lint:
	uv run ruff check src tests

build:
	uv build

# Schema-first OpenAPI export: the Pydantic contract package
# (`policy_atlas.api.contract`) is the sole source of truth; this is the one
# place the document is generated from it. The frontend's generated TS
# client is regenerated from this file's output (`make openapi-sync` at
# root); `make drift-check` at root fails CI if it goes stale.
openapi:
	uv run python -m policy_atlas.api.export_openapi ../frontend/openapi.json
	uv run python -m policy_atlas.api.export_openapi ../frontend/openapi-ops.json --mode ops

# Dependency-vulnerability audit: PyPA/OSV advisories over
# the locked dependency set. Audits the synced environment (= the uv.lock closure;
# the editable first-party project is the one expected skip) rather than an
# exported requirements file: pip-audit's `-r` mode builds a throwaway venv via
# ensurepip, which SIGABRTs under uv-managed CPython on macOS — environment mode
# audits the same pinned set with no venv, identically local and CI.
# Ignore-list policy: an accepted advisory is an explicit `--ignore-vuln <ID>`
# argument here, each carrying an adjacent comment justifying it.
#
# Accepted: three memory-safety advisories against orjson (a fast JSON library).
# No fixed release exists: the newest orjson is also affected, so an upgrade
# does not help. Our own code does not call orjson; it comes in through
# langgraph and langsmith. Remove each line when a fixed orjson is in uv.lock.
#   PYSEC-2026-4403: two JSON keys with the same hash can swap values on read.
#   PYSEC-2026-4405: a read from a memory buffer that was already released.
#   PYSEC-2026-4406: nested arrays can write past the output buffer on write.
audit:
	uv run --with pip-audit pip-audit --skip-editable --progress-spinner=off \
	  --ignore-vuln PYSEC-2026-4403 \
	  --ignore-vuln PYSEC-2026-4405 \
	  --ignore-vuln PYSEC-2026-4406

# DB pre-check: CWD is backend/ here, so `docker compose` must resolve the root
# compose file from the parent dir. Compose v2 walks up looking for
# docker-compose.yml, which finds it in most setups; if it doesn't on a given
# machine, point it explicitly with `-f ../docker-compose.yml`.
verify:
	@if ! docker compose exec db pg_isready -U policy_atlas -q 2>/dev/null; then \
		if ! docker compose -f ../docker-compose.yml exec db pg_isready -U policy_atlas -q 2>/dev/null; then \
			echo "ERROR: Postgres is not running. Run 'make setup' from repo root first." >&2; exit 1; \
		fi \
	fi
	$(MAKE) test
	$(MAKE) typecheck
	$(MAKE) lint
	$(MAKE) build

# The whole fast backend gate: test-fast + typecheck + lint. `make test-changed` is
# the quicker gate for a commit; `make verify` is the full one.
verify-fast:
	@if ! docker compose exec db pg_isready -U policy_atlas -q 2>/dev/null; then \
		if ! docker compose -f ../docker-compose.yml exec db pg_isready -U policy_atlas -q 2>/dev/null; then \
			echo "ERROR: Postgres is not running. Run 'make setup' from repo root first." >&2; exit 1; \
		fi \
	fi
	$(MAKE) test-fast
	$(MAKE) typecheck
	$(MAKE) lint
