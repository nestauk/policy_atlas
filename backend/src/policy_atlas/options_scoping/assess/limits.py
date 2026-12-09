"""The assessment's limits, in one place.

Starting values. ``ASSESS_WIDTH`` is set from a measurement on staging (peak
database connections against the pool, and the provider's rate limits), not
from a laptop run.
"""

from __future__ import annotations

#: Options assessed at the same time, across the whole process: every run's
#: option walks share one pool of this width.
ASSESS_WIDTH = 5

#: The most options one assessment run takes. The start is refused while the
#: shortlist holds more; the unattended follow-on takes the first this many.
ASSESS_LIMIT = 10

#: The most documents one option's first read covers, best screen result first.
#: Set so that it rarely cuts, as the baseline's read limit does.
OPTION_DOCUMENT_LIMIT = 300

#: The most documents the option's search asks each source for.
OPTION_SOURCE_CAP = 150

#: The most searches one lane of an option's search plan runs, in the plan's
#: order; the prompt asks for six to ten.
OPTION_LANE_SEARCH_LIMIT = 12

#: Seconds one option's walk may run, counted from when a worker of the shared
#: pool starts it. A walk still queued for the pool is not timed.
ASSESS_WALK_LIMIT_S = 5400.0

#: The most seconds a parent walk waits for all its option walks, counted from
#: its join, however long they queued for the shared pool. Eight walk limits:
#: room for the run's own rounds and other tasks' walks ahead of them.
ASSESS_WAIT_CEILING_S = 8 * ASSESS_WALK_LIMIT_S

#: Documents (titles and abstracts) sent in one option screen call.
OPTION_SCREEN_BATCH = 25

#: Extraction calls in flight at once on the Options scoping intervention
#: profile; Evidence search keeps the extract default.
SCOPING_EXTRACT_MAX_CONCURRENT = 16
