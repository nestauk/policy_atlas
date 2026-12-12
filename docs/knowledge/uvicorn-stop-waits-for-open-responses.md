---
type: Integration quirk
title: On SIGTERM uvicorn waits for open responses before the app's shutdown runs, and exits 143 even when the stop was clean
description: "uvicorn runs the application's lifespan shutdown only after every open connection has finished or its graceful limit has passed, so an event stream (which never ends by itself) holds the shutdown for the whole limit unless something ends the streams first; the API puts its own SIGTERM handler in front of uvicorn's for that. After a complete, clean shutdown on a signal, uvicorn raises the same signal again, so the process dies of SIGTERM and reports exit code 143 (128 + 15). That code alone does not mean the stop failed."
tags: [api, uvicorn, shutdown, sse, deploy, ecs]
generated:
  by: claude-opus/5.5
  at: 2026-12-12
sources:
  - resource: backend/src/policy_atlas/api/streams.py
    title: "module docstring (the stop); `chain_stop_signal`"
  - resource: backend/src/policy_atlas/api/app.py
    title: "the lifespan calls `chain_stop_signal`"
  - resource: backend/Dockerfile
    title: "`--timeout-graceful-shutdown 100`"
  - resource: "https://github.com/encode/uvicorn/blob/master/uvicorn/server.py"
    title: "`Server.shutdown` (connections, then lifespan); `capture_signals` re-raises the captured signal"
---

# Behaviour

uvicorn (0.51 in this repo) stops in this order on `SIGTERM` (`Server.shutdown`):

1. stop accepting connections and ask each open connection to close;
2. wait for the running requests to finish, up to `--timeout-graceful-shutdown`
   (100 s in `backend/Dockerfile`), then cancel what is left;
3. only then send the lifespan "shutdown" event, which runs the app's own shutdown code.

An event stream is a response that never ends by itself, so with any stream open step 2 waits
the whole limit, and the app's shutdown code (closing claims, finishing model jobs, handing runs back) gets
what is left of the container's stop time. The API therefore installs a signal handler in front of
uvicorn's (`api/streams.py`, `chain_stop_signal`, called from the lifespan in
`api/app.py`): it ends every open stream normally at once, then calls uvicorn's own handler.
Browsers reconnect, with their place, to another process. The handler is placed only when
uvicorn has a handler of its own, so tests do not get it.

After a clean shutdown that began with a signal, uvicorn raises the same signal again
(`capture_signals`), so the default action ends the process "by `SIGTERM`". A shell or a
container reports that as exit code 143 (128 + 15). Read 143 from an API task as "stopped by
the signal", and look at the logs for whether the shutdown finished.

# Watch out

- Anything else that keeps a response open (a long poll, a slow download) holds step 2 the same
  way.
- The worker process (`policy_atlas.worker`) is not run by uvicorn; it has its own signal
  handling in `worker.py`.
