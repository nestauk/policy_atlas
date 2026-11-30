"""The reads package's limits, in one place.

Starting values, set permissive and tuned after the build.
"""

from __future__ import annotations

import threading

#: First-read calls one step makes at once.
FIRST_READ_WIDTH = 12
#: First-read calls in flight across every walk in the process, so several walks
#: share one budget (like the classify slots).
READ_SLOTS = threading.BoundedSemaphore(FIRST_READ_WIDTH)
#: Documents one first-read step reads when its caller gives no limit.
FIRST_READ_LIMIT = 400
#: The most lines of one document a first read is sent; a longer text is cut here
#: and the model is told where.
FIRST_READ_MAX_LINES = 3_000

#: Hits one ``search_text`` call returns; the result says when there were more.
SEARCH_HIT_LIMIT = 40
#: Lines shown on each side of a search hit.
SEARCH_CONTEXT_LINES = 2
#: The most lines one ``read_lines`` call returns.
READ_LINES_MAX = 300
