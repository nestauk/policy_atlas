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
#: Documents the baseline's first read covers: every one that passed the screen,
#: policy documents first (see ``chosen_documents``). Set high so it rarely cuts.
BASELINE_READ_LIMIT = 1_000
#: Documents the baseline's acquire asks each source for.
BASELINE_ACQUIRE_PER_SOURCE = 400
#: The most lines of one document a first read is sent; a longer text is cut here
#: and the model is told where.
FIRST_READ_MAX_LINES = 3_000

#: Hits one ``search_text`` call returns; the result says when there were more.
SEARCH_HIT_LIMIT = 40
#: Fewest letters a search may give, most words, and most documents it loads.
SEARCH_MIN_LETTERS = 3
SEARCH_MAX_WORDS = 8
SEARCH_DOCUMENT_LIMIT = 200
#: Lines shown on each side of a search hit.
SEARCH_CONTEXT_LINES = 2
#: The most lines one ``read_lines`` call returns.
READ_LINES_MAX = 300

#: Tool calls one analyst may make; the turn after the last asks for the paper.
#: Calls a turn asks for beyond this limit are not run, so the last turn may pass
#: it by at most one turn's calls.
ANALYST_TOOL_CALLS = 120
#: Tool calls run from one analyst turn; the rest come back to the model as not
#: run. After a turn of 20 or more calls the provider read nothing from its
#: prompt cache on the next turn, so a turn stays below that.
ANALYST_CALLS_PER_TURN = 16
#: Model turns one analyst may take (each resends the whole history); the last
#: asks for the paper.
ANALYST_TURNS = 40
