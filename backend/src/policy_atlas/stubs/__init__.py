"""Stand-ins for the model and search providers that behave like the real ones under load.

The ordinary stubs (one beside each backend) answer at once and are what the
tests use. This package wraps them for a load test: each call waits as long as
a recorded real call of its step, reports token counts of real size, and can
fail as a provider fails (``timing``); searches return records that name
documents in our own store of test documents (``corpus``); ``load`` puts the
pieces together into the runner's backend bundle. Nothing here is used unless
``STUB_PROFILE`` is set.
"""
