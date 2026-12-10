"""Load the synthetic feedback data into Postgres and build a Metabase dashboard from it.

The dashboard has the six charts of ``feedback_insights.ipynb``. Each chart is a saved
question written in SQL, so you can open it in Metabase and read or change the query.

The script does two things:

1. It copies the four CSV files from ``synthetic_feedback.py`` into their own database
   (``policy_atlas_synthetic_feedback``) in the local Postgres container. It does not
   touch the ``policy_atlas`` database that the app uses.
2. It tells Metabase about that database, then makes one collection, six questions and
   one dashboard. This step needs a Metabase API key from an administrator
   (Admin settings > Authentication > API keys, group "Administrators").

Usage (from ``backend/``, with ``docker compose up -d db`` and Metabase running)::

    uv run python tutorials/synthetic_feedback.py
    METABASE_API_KEY=mb_... uv run python tutorials/metabase_feedback_dashboard.py

Without ``METABASE_API_KEY`` the script does step 1 only. Set ``METABASE_URL`` when
Metabase is not on ``http://localhost:3000``. To build the dashboard again, move the
collection to the trash in Metabase first.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import httpx
import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import JSONB

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent / "data" / "synthetic_feedback"
DATABASE = "policy_atlas_synthetic_feedback"
JSON_COLUMNS = ("payload", "jobs")

# The local Postgres container, as set in ``docker-compose.yml``.
POSTGRES_USER = POSTGRES_PASSWORD = "policy_atlas"
POSTGRES_PORT = 5432
POSTGRES_URL = f"postgresql+psycopg://{POSTGRES_USER}:{POSTGRES_PASSWORD}@127.0.0.1:{POSTGRES_PORT}"
# Metabase runs in its own container, where "localhost" is that container. This name
# is how a container reaches a port on the computer (Docker Desktop).
POSTGRES_HOST_FROM_METABASE = "host.docker.internal"

METABASE_URL = os.environ.get("METABASE_URL", "http://localhost:3000")
COLLECTION = "In-app feedback (synthetic data)"
DESCRIPTION = "Synthetic data from backend/tutorials/synthetic_feedback.py. Not real feedback."
GRID_WIDTH, CARD_WIDTH, CARD_HEIGHT = 24, 12, 7

# The same colours as the notebook.
BLUE, GREY, RED, ORANGE = "#257de0", "#c2c2c2", "#ec4647", "#f47230"
ANSWER_COLOURS = {"Yes, as it is": BLUE, "Yes, with edits": GREY, "No": RED}

# Free-text departments become one name each. A spelling that is not in the list shows
# as its own group in the charts, so you can see it and add it.
DEPARTMENT = """case
        when lower(trim(p.department)) in ('department for education', 'dept for education', 'dfe')
            then 'DfE'
        when lower(trim(p.department)) in
            ('department of health and social care', 'dept of health & social care', 'dhsc')
            then 'DHSC'
        else 'Not mapped: ' || p.department
    end"""

# The active (not retracted) ratings, without the "Not now" answers.
RATED = f"""with rated as (
    select e.user_id, e.created_at, e.payload ->> 'use_intent' as answer, {DEPARTMENT} as dept
    from feedback_event e
    join user_profile p on p.user_id = e.user_id
    where e.kind = 'use_intent'
      and e.retracted_at is null
      and e.payload ->> 'use_intent' <> 'dismissed'
)"""

# One column for each answer: its share of the rated reports, in percent.
ANSWER_SHARES = ",\n    ".join(
    f"round(100.0 * count(*) filter (where answer = '{answer}') / count(*), 1) as \"{label}\""
    for answer, label in zip(("as_is", "with_edits", "no"), ANSWER_COLOURS, strict=True)
)

CHARTS = [
    {
        "name": "Would you use this report in your work? Share of rated reports (%)",
        "display": "bar",
        "sql": f"""{RATED}
select coalesce(dept, 'All') as "Department",
    {ANSWER_SHARES}
from rated
group by rollup (dept)
order by grouping(dept), dept""",
        "settings": {
            "graph.dimensions": ["Department"],
            "graph.metrics": list(ANSWER_COLOURS),
            "stackable.stack_type": "stacked",
            "graph.show_stack_values": "series",  # a value on each part, not the total
        },
        "colours": ANSWER_COLOURS,
    },
    {
        "name": "Share of each answer, by week (%)",
        "display": "line",
        "sql": f"""{RATED}
select date_trunc('week', created_at at time zone 'UTC')::date as "Week that starts on",
    {ANSWER_SHARES}
from rated
group by 1
order by 1""",
        "settings": {
            "graph.dimensions": ["Week that starts on"],
            "graph.metrics": list(ANSWER_COLOURS),
            "graph.show_values": False,  # 39 values on the lines are too many to read
        },
        "colours": ANSWER_COLOURS,
    },
    {
        "name": "Users in each band of average score (0 = always No, 2 = always Yes, as it is)",
        "display": "bar",
        "sql": f"""{RATED},
per_user as (
    select dept, user_id,
        avg(case answer when 'as_is' then 2 when 'with_edits' then 1 else 0 end) as score
    from rated
    group by dept, user_id
),
banded as (
    select dept,
        case
            when score <= 0.5 then '0 to 0.5'
            when score <= 1 then '0.5 to 1'
            when score <= 1.5 then '1 to 1.5'
            else '1.5 to 2'
        end as band
    from per_user
)
select band as "User's average score", dept as "Department", count(*) as "Users"
from banded
group by band, dept
-- The "C" order compares character codes. The default order ignores the spaces and
-- the points, so it puts "0.5 to 1" before "0 to 0.5".
order by band collate "C", dept""",
        "settings": {
            "graph.dimensions": ["User's average score", "Department"],
            "graph.metrics": ["Users"],
        },
        "colours": {"DfE": BLUE, "DHSC": ORANGE},
    },
    {
        "name": "Problem reports of each kind",
        "display": "row",
        "sql": """select payload ->> 'problem_kind' as "Problem kind", count(*) as "Reports"
from feedback_event
where kind = 'problem_report' and retracted_at is null
group by 1
order by 2 desc""",
        "settings": {"graph.dimensions": ["Problem kind"], "graph.metrics": ["Reports"]},
        "colours": {"Reports": BLUE},
    },
    {
        "name": "Most reports have no flagged claim",
        "display": "bar",
        "sql": """with flags as (
    select capability_run_id, count(*) as flags
    from feedback_event
    where kind = 'claim_flag' and retracted_at is null
    group by 1
)
select case when coalesce(f.flags, 0) >= 4 then '4 or more' else coalesce(f.flags, 0)::text end
        as "Flags on the report",
    count(*) as "Reports"
from tasks t
left join flags f on f.capability_run_id = t.capability_run_id
group by 1
order by 1""",
        "settings": {
            "graph.dimensions": ["Flags on the report"],
            "graph.metrics": ["Reports"],
            "graph.x_axis.scale": "ordinal",
        },
        "colours": {"Reports": BLUE},
    },
    {
        "name": "Where the pipeline lost each missing paper, in the order of the pipeline",
        "display": "row",
        "sql": """select s.stage as "Failure stage", count(lost.failure_stage) as "Missing papers"
from unnest(array['not_retrieved', 'screened_out_s1', 'screened_out_s2', 'not_selected',
                  'not_cited', 'cited', 'unresolved']) with ordinality as s (stage, position)
left join (
    select r.failure_stage
    from missing_paper_resolution r
    join feedback_event e on e.feedback_event_id = r.feedback_event_id
    where e.kind = 'missing_paper' and e.retracted_at is null
) lost on lost.failure_stage = s.stage
group by s.stage, s.position
order by s.position""",
        "settings": {"graph.dimensions": ["Failure stage"], "graph.metrics": ["Missing papers"]},
        "colours": {"Missing papers": BLUE},
    },
]


def load_tables() -> None:
    """Copy the synthetic CSV files into their own Postgres database.

    Each file becomes one table with the name of the file. A table that exists is
    replaced. ``payload`` and ``jobs`` become JSONB columns, as in the real tables, and
    each ``*_at`` column becomes a timestamp.
    """
    admin = create_engine(f"{POSTGRES_URL}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        exists = connection.scalar(
            text("select 1 from pg_database where datname = :name"), {"name": DATABASE}
        )
        if not exists:
            connection.execute(text(f'create database "{DATABASE}"'))

    engine = create_engine(f"{POSTGRES_URL}/{DATABASE}")
    for path in sorted(DATA_DIR.glob("*.csv")):
        frame = pd.read_csv(path)
        for column in frame.columns:
            if column.endswith("_at"):
                frame[column] = pd.to_datetime(frame[column], utc=True)
            if column in JSON_COLUMNS:
                frame[column] = frame[column].map(json.loads)
        json_types = {column: JSONB for column in JSON_COLUMNS if column in frame}
        frame.to_sql(path.stem, engine, if_exists="replace", index=False, dtype=json_types)
        logger.info("Loaded %s rows into %s.%s", f"{len(frame):,}", DATABASE, path.stem)


def metabase_database_id(client: httpx.Client) -> int:
    """Get the id of the Metabase connection to the synthetic database, and add it if needed.

    Args:
        client: A client for the Metabase API with an administrator's API key.

    Returns:
        The id that Metabase gives to the database connection.
    """
    for database in client.get("/api/database").json()["data"]:
        if database["name"] == COLLECTION:
            return database["id"]
    details = {
        "host": POSTGRES_HOST_FROM_METABASE,
        "port": POSTGRES_PORT,
        "dbname": DATABASE,
        "user": POSTGRES_USER,
        "password": POSTGRES_PASSWORD,
        "ssl": False,
    }
    body = {"engine": "postgres", "name": COLLECTION, "details": details}
    return client.post("/api/database", json=body).json()["id"]


def build_dashboard(client: httpx.Client) -> str:
    """Make the collection, one question for each chart, and the dashboard.

    Each question is run one time, so a query that fails stops the script here and not
    later in the browser.

    Args:
        client: A client for the Metabase API with an administrator's API key.

    Returns:
        The URL of the new dashboard.

    Raises:
        SystemExit: If the collection is already there.
    """
    # Not "GET /api/collection": Metabase v0.63 answers that with an error for an API key.
    top_level = client.get("/api/collection/root/items", params={"models": "collection"}).json()
    if any(collection["name"] == COLLECTION for collection in top_level["data"]):
        raise SystemExit(f'Metabase has a collection "{COLLECTION}". Move it to the trash first.')

    database_id = metabase_database_id(client)
    collection_id = client.post(
        "/api/collection", json={"name": COLLECTION, "description": DESCRIPTION}
    ).json()["id"]

    dashcards = []
    for position, chart in enumerate(CHARTS):
        settings = {
            "graph.show_values": True,
            **chart["settings"],
            "series_settings": {
                name: {"color": colour} for name, colour in chart["colours"].items()
            },
        }
        card = client.post(
            "/api/card",
            json={
                "name": chart["name"],
                "display": chart["display"],
                "collection_id": collection_id,
                "visualization_settings": settings,
                "dataset_query": {
                    "type": "native",
                    "database": database_id,
                    "native": {"query": chart["sql"]},
                },
            },
        ).json()
        result = client.post(f"/api/card/{card['id']}/query").json()
        assert result["status"] == "completed" and result["row_count"] > 0, (
            chart["name"],
            result.get("error"),
        )
        dashcards.append(
            {
                "id": -(position + 1),  # a negative id tells Metabase that the card is new
                "card_id": card["id"],
                "col": position * CARD_WIDTH % GRID_WIDTH,
                "row": position * CARD_WIDTH // GRID_WIDTH * CARD_HEIGHT,
                "size_x": CARD_WIDTH,
                "size_y": CARD_HEIGHT,
            }
        )

    dashboard_id = client.post(
        "/api/dashboard",
        json={"name": COLLECTION, "description": DESCRIPTION, "collection_id": collection_id},
    ).json()["id"]
    client.put(f"/api/dashboard/{dashboard_id}", json={"dashcards": dashcards})
    return f"{METABASE_URL}/dashboard/{dashboard_id}"


def main() -> None:
    """Load the tables, then build the dashboard when there is a Metabase API key."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx logs each request at INFO
    load_tables()

    api_key = os.environ.get("METABASE_API_KEY")
    if not api_key:
        logger.info("METABASE_API_KEY is not set, so the dashboard is not built.")
        return
    with httpx.Client(
        base_url=METABASE_URL,
        headers={"x-api-key": api_key},
        timeout=60,
        event_hooks={"response": [lambda response: response.raise_for_status()]},
    ) as client:
        logger.info("Dashboard: %s", build_dashboard(client))


if __name__ == "__main__":
    main()
