"""Which deploy path the new release's migrations allow.

deploy.sh runs this file inside the new image's migration task (as
``python -c``), before anything changes, and reads only the exit code:

* 0: every migration the database has not run yet sets the module-level
  ``compatible_with_previous = True``, so the release that is running can
  keep running on the new schema: a rolling deploy.
* 10: at least one says False or says nothing: a full-stop deploy. Also
  when ``deploy_state.no_claims`` is still set: an earlier full stop failed
  part-way, and running the full stop again finishes it (its last steps let
  workers take runs again), whatever the migrations say.
* 20: the database has no ``deploy_state`` table (the running release
  predates the run queue), or the table has no row (the first deploy's
  take-over has not finished; it writes the row last): the first deploy
  (infra/DEPLOYMENT.md), run again from the start.

Needs DATABASE_URL, and ALEMBIC_CONFIG where the Alembic settings file is
not the image's /app/alembic.ini.
"""
import os
import sys

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

script = ScriptDirectory.from_config(Config(os.environ.get("ALEMBIC_CONFIG", "/app/alembic.ini")))
with create_engine(os.environ["DATABASE_URL"]).connect() as connection:
    if not inspect(connection).has_table("deploy_state"):
        print("deploy path: first (no deploy_state table)")
        sys.exit(20)
    state = connection.execute(text("SELECT no_claims FROM deploy_state")).first()
    if state is None:
        print("deploy path: first (deploy_state has no row: the take-over has not run)")
        sys.exit(20)
    no_claims = bool(state.no_claims)
    current = tuple(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
new = [
    revision
    for revision in script.iterate_revisions("heads", current or "base")
    if revision.revision not in current
]
compatible = [getattr(revision.module, "compatible_with_previous", False) is True for revision in new]
for revision, says_yes in zip(new, compatible):
    print(f"new migration {revision.revision}: compatible_with_previous={says_yes}")
if no_claims:
    print("deploy path: full stop (no_claims is still set: an earlier full stop did not finish)")
sys.exit(0 if all(compatible) and not no_claims else 10)
