.PHONY: setup dev dev-ops dev-seed test test-fast test-changed typecheck lint build verify verify-fast eval-check okf-validate audit audit-paths rules-check prompt-guard eval-search-recall frontend-install openapi-sync drift-check font-guard frontend-verify frontend-verify-fast fe-api-smoke deploy-build-guard-test deploy-migration-wait-test waf-report-test infra-setup deploy-check deploy-update deploy-bootstrap

# Root Makefile (025 A.2 monorepo hoist): the Python project lives in
# backend/; this Makefile owns the shared db service + the root-level gates
# (OKF conformance, cross-tree path audit) and delegates everything else so
# every pre-hoist target name keeps working unchanged from repo root.

setup:
	docker compose up -d db
	@echo "Waiting for Postgres to be healthy..."
	@# The postgres image starts a temporary server during init, answers
	@# queries, then shuts down for the real start. One successful SELECT is
	@# not enough — require two in a row, then retry createdb until it sticks.
	@ready=0; \
	until [ $$ready -ge 2 ]; do \
	  if docker compose exec -T db psql -U policy_atlas -d policy_atlas -tc "SELECT 1" >/dev/null 2>&1; then \
	    ready=$$((ready + 1)); \
	  else \
	    ready=0; \
	  fi; \
	  sleep 1; \
	done
	@echo "DB ready."
	@until docker compose exec -T db psql -U policy_atlas -tc \
		"SELECT 1 FROM pg_database WHERE datname='policy_atlas_test'" 2>/dev/null | grep -q 1 \
		|| docker compose exec -T db createdb -U policy_atlas policy_atlas_test; do sleep 1; done
	@echo "Test DB ready (policy_atlas_test)."
	$(MAKE) -C backend setup

# Ops CLI wrappers. The old `staging-user` /
# `prod-user` / `cognito-user` targets stay deleted (they took a password on
# argv, suppressed the invitation, and left the account unenrolled — pinned by
# test_the_user_provisioning_make_targets_are_deleted). These wrappers avoid
# what killed them:
#   - no credential on argv or in a variable: scripts/ops_run.sh assembles
#     DATABASE_URL in-process from Secrets Manager, opens/reuses the § 6
#     tunnel, checks the AWS session, and fetches the pool id from SSM.
#     PA_OPS_ACCOUNT_<ENV> stays operator-exported — deriving it here would
#     make the environment guard's account leg a tautology;
#   - the targets only map VAR names to flag names and forward. The CLI's own
#     parser is the sole grammar authority: mutually exclusive pairs
#     (EMAIL/SUB, TASK/PROJECT) are forwarded as given and ITS refusal is
#     the error you see;
#   - backend/tests/ops/test_make_wrappers.py dry-runs every target and parses the
#     assembled argv with the real parser, so Makefile↔CLI drift fails `make
#     verify`;
#   - the tty passes through, so the environment guard's typed day-zero
#     confirmation still reaches a human.
# Usage: make user-create ENV=staging EMAIL=a@b.org NAME="A Name" [ORG="Org"]
# Omit ORG to create the account in no organisation.
#        make org-domain-add ENV=staging DOMAIN=b.org ORG="Org"
#        make user-deactivate ENV=staging EMAIL=a@b.org   (or SUB=<cognito sub>, not both)
#        make user-reissue ENV=staging EMAIL=a@b.org   (new temporary password)
#        make user-reset-app ENV=staging EMAIL=a@b.org   (lost phone: show the QR code again)
# Optional on every target: OPERATOR="ticket-123" (an annotation; the STS ARN
# is logged regardless).
# The wrappers forward through scripts/ops_run.sh to the real CLI
# (`uv run python -m policy_atlas.ops`); see that package for the command tree.
# OPS_COMMON rides immediately after ENV because --operator is a top-level
# flag: argparse refuses it after the subcommand (pinned by the wrapper tests).
ops-require = $(foreach v,$(1),$(if $($(v)),,$(error $(v)=... is required for this target)))
OPS_COMMON = $(if $(OPERATOR),--operator "$(OPERATOR)")

.PHONY: org-create user-create user-enrol user-resync user-reissue user-reset-app user-de-enrol rows-assign admin-grant admin-revoke ops-grant ops-revoke org-domain-add org-domain-remove user-deactivate user-reactivate

org-create:
	@$(call ops-require,ENV NAME) scripts/ops_run.sh $(ENV) $(OPS_COMMON) org create --name "$(NAME)"
org-domain-add:
	@$(call ops-require,ENV DOMAIN ORG) scripts/ops_run.sh $(ENV) $(OPS_COMMON) org domain add --domain "$(DOMAIN)" --org "$(ORG)"
org-domain-remove:
	@$(call ops-require,ENV DOMAIN) scripts/ops_run.sh $(ENV) $(OPS_COMMON) org domain remove --domain "$(DOMAIN)"
user-create:
	@$(call ops-require,ENV EMAIL NAME) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user create --email "$(EMAIL)" --display-name "$(NAME)" $(if $(ORG),--org "$(ORG)") $(if $(INVITE),--invite "$(INVITE)")
user-enrol:
	@$(call ops-require,ENV EMAIL NAME ORG) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user enrol --email "$(EMAIL)" --display-name "$(NAME)" --org "$(ORG)"
user-resync:
	@$(call ops-require,ENV EMAIL) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user resync --email "$(EMAIL)"
user-reissue:
	@$(call ops-require,ENV EMAIL) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user reissue --email "$(EMAIL)"
user-reset-app:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user reset-app $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
user-de-enrol:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user de-enrol $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
user-deactivate:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user deactivate $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
user-reactivate:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) user reactivate $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
rows-assign:
	@$(call ops-require,ENV ORG) scripts/ops_run.sh $(ENV) $(OPS_COMMON) rows assign $(if $(TASK),--task "$(TASK)") $(if $(PROJECT),--project "$(PROJECT)") --org "$(ORG)"
admin-grant:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) admin grant $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
admin-revoke:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) admin revoke $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
ops-grant:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) ops grant $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")
ops-revoke:
	@$(call ops-require,ENV) scripts/ops_run.sh $(ENV) $(OPS_COMMON) ops revoke $(if $(EMAIL),--email "$(EMAIL)") $(if $(SUB),--sub "$(SUB)")

# Run the whole app locally: API on :8000 + Vite on :5173, one Ctrl-C stops
# both. Self-contained auth: initialises the dev issuer on first run
# (backend/.dev-issuer, gitignored), mints a fresh 4h token, and injects it
# as VITE_DEV_TOKEN so the SPA signs in by itself.
dev:
	@! lsof -ti :8000 -sTCP:LISTEN >/dev/null || \
	  { echo "port 8000 already in use:"; lsof -i :8000 -sTCP:LISTEN; exit 1; }
	@test -d backend/.dev-issuer || \
	  (cd backend && uv run python -m policy_atlas.api.dev_issuer init --dir .dev-issuer)
	@(trap 'kill 0' INT TERM EXIT; \
	  POLICY_ATLAS_FEATURES_ON=evidence_search,options_scoping,theory_of_change TASK_QUOTA_PER_YEAR=100000 $(MAKE) -C backend dev & \
	  token=$$(cd backend && uv run python -m policy_atlas.api.dev_issuer mint \
	    --dir .dev-issuer --sub dev-user --client-id policy-atlas-dev \
	    --ttl 14400 2>/dev/null | tail -1); \
	  cd frontend && VITE_DEV_TOKEN="$$token" pnpm dev & \
	  wait)

# Run the ops pages locally against the real ops server: the ops server on
# :8001 and its pages on http://localhost:5175, one Ctrl-C stops both. It can
# run beside `make dev` (same database, same dev issuer). Signs in as dev-user,
# who gets the ops role here; run `make dev-seed` once first. Local differences
# from the deployed ops server: it uses the database owner's login, not the
# restricted `pa_ops` login, and it cannot send email (those routes answer 503).
# Invite links point at http://localhost:5173, the page `make dev` serves.
dev-ops:
	@! lsof -ti :8001 -sTCP:LISTEN >/dev/null || \
	  { echo "port 8001 already in use:"; lsof -i :8001 -sTCP:LISTEN; exit 1; }
	@test -d backend/.dev-issuer || \
	  (cd backend && uv run python -m policy_atlas.api.dev_issuer init --dir .dev-issuer)
	@uv run --project backend python scripts/dev_org_seed.py --ops-only
	@(trap 'kill 0' INT TERM EXIT; \
	  (cd backend && POLICY_ATLAS_SERVICE_ROLE=ops \
	    PUBLIC_SITE_URL=http://localhost:5173 \
	    POLICY_ATLAS_FEATURES_ON=evidence_search,options_scoping,theory_of_change TASK_QUOTA_PER_YEAR=100000 \
	    uv run --env-file .env uvicorn policy_atlas.api.app:create_app --factory --reload --port 8001) & \
	  token=$$(cd backend && uv run python -m policy_atlas.api.dev_issuer mint \
	    --dir .dev-issuer --sub dev-user --client-id policy-atlas-dev \
	    --ttl 14400 2>/dev/null | tail -1); \
	  cd frontend && VITE_DEV_TOKEN="$$token" pnpm exec vite --config vite.ops.config.ts --port 5175 --strictPort & \
	  wait)

# Seed the LOCAL dev DB with "Dev Org" + three enrolled identities so the 033
# tenancy UI is visible in `make dev` (which signs in as dev-user, the owner).
# Local-only: the script refuses non-localhost hosts and *_test databases.
dev-seed:
	uv run --project backend python scripts/dev_org_seed.py

test:
	$(MAKE) -C backend test

test-fast:
	$(MAKE) -C backend test-fast

# The backend tests of the areas this branch changed, slow ones too, and the guards the
# change triggers, then type check and lint (BASE=<git ref>, default origin/dev;
# FAST=1 for the fast tests only). See backend/Makefile.
test-changed:
	$(MAKE) -C backend test-changed

typecheck:
	$(MAKE) -C backend typecheck

lint:
	$(MAKE) -C backend lint

build:
	$(MAKE) -C backend build

okf-validate:
	uv run --project backend python scripts/okf_validate.py

# Dependency-vulnerability audit — delegates to backend,
# where the locked dependency set actually lives.
audit:
	$(MAKE) -C backend audit

# Cross-tree path audit (025 A.2): fails if a tracked file references a
# hoisted backend/ path as repo-root-relative instead of backend/-relative.
audit-paths:
	uv run --project backend python scripts/audit_paths.py

# Path-scoped rule files (.claude/rules/): fails if a `paths:` pattern matches no
# tracked file, or a rule names a repository path that no longer exists.
rules-check:
	uv run --project backend python scripts/rules_check.py

# Prompt-family content-hash guard: fails if any prompt-bearing
# module or prompt text file drifted from its committed hash (scripts/prompt_hashes.json) — prompt
# surfaces change only as named, deliberate slice work.
prompt-guard:
	uv run --project backend python scripts/prompt_hash_guard.py

# Search + screening recall against the golden dataset at production depth
# settings, recorded as Langfuse dataset runs (scripts/evals/search/README.md).
# A GitHub Actions version is parked in .github/workflows-disabled/ (not live:
# each run spends provider credits and up to an hour of Actions minutes). Needs
# the live API keys and Langfuse keys in backend/.env (or the environment).
# Records only — it does not pass or fail on the numbers.
# Example: make eval-search-recall ARGS="--depths rapid"
eval-search-recall:
	uv run --project backend --env-file backend/.env python scripts/evals/search/checks/production_recall.py $(ARGS)

# The eval scripts' own checks: pure self-tests (no network, no database, no model
# calls) and ruff on scripts/evals/search and scripts/evals/screening, which `make lint`
# does not cover. Runs inside verify and verify-fast so a broken eval script fails the
# gate instead of the next person who runs it by hand.
eval-check:
	uv run --project backend python scripts/evals/search/tests/test_ground_truth.py
	uv run --project backend python scripts/evals/search/tests/test_measure.py
	uv run --project backend ruff check scripts/evals/search
	uv run --project backend ruff format --check scripts/evals/search
	uv run --project backend python scripts/evals/screening/tests/test_screening.py
	uv run --project backend ruff check scripts/evals/screening
	uv run --project backend ruff format --check scripts/evals/screening
	uv run --project backend python scripts/evals/post_screening_and_synthesis/tests/test_synthesis.py
	uv run --project backend ruff check scripts/evals/post_screening_and_synthesis
	uv run --project backend ruff format --check scripts/evals/post_screening_and_synthesis
	uv run --project backend python scripts/evals/options_scoping/tests/test_options_scoping_evals.py
	uv run --project backend ruff check scripts/evals/options_scoping
	uv run --project backend ruff format --check scripts/evals/options_scoping

# Installs frontend dependencies from the committed lockfile.
# A prerequisite for drift-check (and any other frontend gate) in CI, where
# node_modules doesn't already exist; separated from drift-check itself so
# CI can cache/install once and reuse it across steps.
frontend-install:
	cd frontend && pnpm install --frozen-lockfile

# Regenerates both committed schema-first artifacts from the Pydantic
# contract: the OpenAPI document, then the TypeScript types
# generated from it. Run this whenever `make drift-check` fails.
openapi-sync:
	$(MAKE) -C backend openapi
	cd frontend && pnpm run gen
	cd frontend && pnpm run gen:ops

# Schema-first drift gate: one schema generates both API
# ends, so this fails the build the moment either committed artifact
# (frontend/openapi.json, frontend/src/api/gen/types.ts) stops matching what
# the backend contract actually produces. Requires frontend/node_modules
# (`make frontend-install`).
drift-check:
	@tmp_openapi=$$(mktemp) && \
	uv run --project backend python -m policy_atlas.api.export_openapi "$$tmp_openapi" && \
	if ! diff -u frontend/openapi.json "$$tmp_openapi"; then \
		echo "ERROR: frontend/openapi.json is stale relative to the backend contract." >&2; \
		echo "Run 'make openapi-sync' to regenerate it, then commit the result." >&2; \
		rm -f "$$tmp_openapi"; exit 1; \
	fi; \
	rm -f "$$tmp_openapi"
	@tmp_types=$$(mktemp) && \
	(cd frontend && pnpm exec openapi-typescript openapi.json -o "$$tmp_types") && \
	if ! diff -u frontend/src/api/gen/types.ts "$$tmp_types"; then \
		echo "ERROR: frontend/src/api/gen/types.ts is stale relative to frontend/openapi.json." >&2; \
		echo "Run 'make openapi-sync' to regenerate it, then commit the result." >&2; \
		rm -f "$$tmp_types"; exit 1; \
	fi; \
	rm -f "$$tmp_types"
	@tmp_openapi_ops=$$(mktemp) && \
	uv run --project backend python -m policy_atlas.api.export_openapi "$$tmp_openapi_ops" --mode ops && \
	if ! diff -u frontend/openapi-ops.json "$$tmp_openapi_ops"; then \
		echo "ERROR: frontend/openapi-ops.json is stale relative to the ops contract." >&2; \
		rm -f "$$tmp_openapi_ops"; exit 1; \
	fi; \
	rm -f "$$tmp_openapi_ops"
	@tmp_types_ops=$$(mktemp) && \
	(cd frontend && pnpm exec openapi-typescript openapi-ops.json -o "$$tmp_types_ops") && \
	if ! diff -u frontend/src/api/gen/types-ops.ts "$$tmp_types_ops"; then \
		echo "ERROR: frontend/src/api/gen/types-ops.ts is stale relative to frontend/openapi-ops.json." >&2; \
		rm -f "$$tmp_types_ops"; exit 1; \
	fi; \
	rm -f "$$tmp_types_ops"
	@echo "drift-check: OK"

# Font-binary guard: Averta/Zosia are licensed
# for the web app but their binaries must NEVER be committed to this
# open-source repo — locally they live untracked and load via @font-face;
# everything must render on the fallback stack without them. Catches an
# accidental `git add -f`.
font-guard:
	@if git ls-files | grep -E '\.(woff2?|otf|ttf|eot)$$'; then \
		echo "ERROR: font binaries must never be committed (licensed assets)." >&2; exit 1; \
	fi
	@echo "font-guard: no font binaries tracked"

# The frontend gate lane: typecheck · lint · vitest · build.
# Requires frontend/node_modules (make frontend-install).
# The build step calls the bundler directly: `pnpm build` would type-check a
# second time, and the first step already did. Deploys still run `pnpm build`.
frontend-verify:
	cd frontend && pnpm typecheck && pnpm lint && pnpm test && pnpm exec vite build

# The quick frontend check for a commit between polish rounds: type check, lint and
# unit tests, without the production build. `make verify-fast` covers the backend
# only, so a frontend-only commit needs this target to be green.
frontend-verify-fast:
	cd frontend && pnpm typecheck && pnpm lint && pnpm test

# Thin browser smoke against the real local API: fresh dev-issuer credentials,
# real Postgres, real CORS/base URL/auth transport, and the API SSE stream.
# The script owns process lifecycle and leaves its temporary issuer material
# behind only for the duration of the command.
fe-api-smoke:
	bash scripts/fe_api_smoke.sh

# Verifies deploy.sh's production VITE_* refusal directly once D.1 lands.
# It deliberately reports a clear skip while that documented interface is absent.
# CI runs this target, so it also runs the migration-waiter check below.
deploy-build-guard-test: deploy-migration-wait-test waf-report-test
	bash scripts/test_deploy_build_guard.sh

# Checks deploy.sh's migration waiter against a stubbed `aws`: polls
# until STOPPED, fails loudly on a non-zero exit or after MIGRATION_WAIT_MAX_S.
deploy-migration-wait-test:
	bash scripts/test_deploy_migration_wait.sh

# Checks the read-only WAF count-week report against recorded-shaped AWS output.
waf-report-test:
	bash scripts/test_waf_report.sh

# GitHub Actions and operators share these deployment entry points. DEPLOY_ENV
# selects one committed environment across infra/*_config.json; deploy-check is
# intentionally side-effect-free so workflows can fail before requesting OIDC.
infra-setup:
	$(MAKE) -C infra setup

deploy-check:
	@test -n "$(DEPLOY_ENV)" || \
		{ echo "usage: make deploy-check DEPLOY_ENV=<environment>" >&2; exit 2; }
	PA_DEPLOY_ENV_NAME="$(DEPLOY_ENV)" bash scripts/deploy.sh check

deploy-update: deploy-check infra-setup
	PA_DEPLOY_ENV_NAME="$(DEPLOY_ENV)" bash scripts/deploy.sh update

deploy-bootstrap: deploy-check infra-setup
	PA_DEPLOY_ENV_NAME="$(DEPLOY_ENV)" bash scripts/deploy.sh bootstrap

verify:
	@if ! docker compose exec db pg_isready -U policy_atlas -q 2>/dev/null; then \
		echo "ERROR: Postgres is not running. Run 'make setup' first." >&2; exit 1; \
	fi
	$(MAKE) okf-validate
	$(MAKE) -C backend verify
	$(MAKE) eval-check
	$(MAKE) -C infra test
	$(MAKE) audit-paths
	$(MAKE) rules-check
	$(MAKE) prompt-guard
	$(MAKE) font-guard
	$(MAKE) drift-check
	$(MAKE) frontend-verify

# The whole fast backend gate: test-fast + typecheck + lint. `make test-changed` is
# the quicker gate for a commit; `make verify` is the full one.
verify-fast:
	$(MAKE) -C backend verify-fast
	$(MAKE) eval-check
