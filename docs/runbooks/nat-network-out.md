# nat-network-out

## What this alarm means

The busiest NAT (Network Address Translation) instance sent more than 1 GB (gigabyte) in
5 minutes, three periods in a row. A NAT instance is the small server that carries all
our outbound internet traffic from the private network: document downloads, search
providers and AI (artificial intelligence) model calls. 1 GB in 5 minutes is about
27 Mbit/s (megabits per second), near the 32 Mbit/s base speed of a `t4g.nano`. Above
it, traffic slows. Users may see slow document reading.

## Which on-call question it answers

"How close are we to a limit: database memory and connections, the token caps, the worker
cap?"

## Act now or this week

Act this week.

## First thing to check

The dashboard `policy-atlas-v3` (CloudWatch, then Dashboards), widget "Ingest queue".
Does the traffic match a burst of documents? Then the alarm's own graph (CloudWatch, then
Alarms, then `policy-atlas-v3-nat-network-out`) for how long it lasted.

## Likely causes and what to do

1. **Many documents read at once.** Up to 20 copies of the ingest function download in
   parallel. It passes with the load. Nothing to do.
2. **Steady high traffic.** Busy days stay near the line. A larger NAT instance is the
   `instance_type` of fck-nat (the NAT tool we use) in `infra/network_config.json`; it
   costs a few dollars a month and changes production: the owner decides.
3. **Unexpected traffic.** The traffic does not match documents or runs. Tell the DevOps
   engineer at once.

## Who to ask

The DevOps engineer.

## Related alarms

`ingest-queue-age`, `ingest-function-errors`.
