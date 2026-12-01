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
#: The option's search asks each source for this many too.
OPTION_DOCUMENT_LIMIT = 150

#: The most searches one lane of an option's search plan runs, in the plan's
#: order; the prompt asks for six to ten.
OPTION_LANE_SEARCH_LIMIT = 12

#: Seconds the parent walk waits for one round of option walks (one pool width).
#: The whole wait is ``ceil(options / ASSESS_WIDTH)`` rounds.
ASSESS_WAIT_PER_ROUND_S = 5400.0

#: Documents (titles and abstracts) sent in one option screen call.
OPTION_SCREEN_BATCH = 25
