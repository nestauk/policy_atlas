"""The check walk: the steps that test a theory of change against the evidence.

One module per chain step, with its prompt beside it as ``*_prompt.py``:
``selecting`` (``toc_select`` and ``toc_search_new``), ``discover``, ``merge``,
``judge``, ``figures``, ``choose`` and ``summarise``. ``shared`` holds the reads
every step uses; ``grade`` holds the evidence verdict rule (simplified BEAM).

Each step has the shape ``(io, *, task_id, run_id, context, backend)``: ``io``
(:class:`~policy_atlas.runtime.step_io.StepIO`) gives it short reads and writes,
so no connection is held while a model is called. It writes through
:mod:`~policy_atlas.theory_of_change.store`.
"""
