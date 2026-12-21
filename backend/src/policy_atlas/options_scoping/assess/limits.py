"""The assessment's limits, in one place.

Starting values. The limits shared across the process (the pool width and
the walk's time limits) are settings: see ``policy_atlas.core.limits``.
"""

from __future__ import annotations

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

#: Documents (titles and abstracts) sent in one option screen call.
OPTION_SCREEN_BATCH = 25

#: Extraction calls in flight at once on the Options scoping intervention
#: profile; Evidence search keeps the extract default.
SCOPING_EXTRACT_MAX_CONCURRENT = 16
