# api-memory

## What this alarm means

One API (Application Programming Interface, the web server) process used more than 80%
of its memory for 15 minutes. With the workers as their own service, the API only
answers web requests and is small: 1 vCPU (virtual processor) and 2 GiB. If the workers
are turned off (`worker_mode: in_process`), the API walks the runs itself and needs more
memory. If an API process reaches 100%, the system kills it (see
`container-out-of-memory`). Users do not feel it yet.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week. Act now if `container-out-of-memory` or `api-5xx-rate` fires too.

## First thing to check

The dashboard `policy-atlas-v3`: "Service memory (%)" next to "API requests and server
errors". Does memory follow the request count? Then check which worker mode the
environment runs:

```bash
grep -n '"worker_mode"' infra/pa_config.json
```

## Likely causes and what to do

1. **Many open pages.** Each open run page holds an event stream. If memory follows
   traffic, autoscaling adds a second API process on processor load, not memory. Raise
   `backend.service_mode_size.memory_limit_mib` in `infra/pa_config.json` (config change
   and deploy: the owner decides).
2. **The API walks runs** (`worker_mode: in_process`). Then it uses the large size
   (`backend.memory_limit_mib`) and the run cap `backend.run_executor_max`. Treat it as
   `worker-memory`.
3. **Memory that never comes back.** A leak: tell the DevOps engineer.

## Who to ask

The DevOps engineer.

## Related alarms

`container-out-of-memory`, `worker-memory`, `api-5xx-rate`.
