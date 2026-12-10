import { useEffect, useState } from "react";

import { useNetworkBlocked } from "../../api/networkBlocked";
import { cn } from "../brand/cn";
import type { RunStreamState } from "../../store/types";

/** The connection notice while the firewall blocks this browser. */
export const BLOCKED_CONNECTION_LINE = "Too many requests from your network. Policy Atlas will reconnect by itself.";

/** Live-stream disconnect signal, with a stale-data warning after 30
 *  seconds. Only a lapsed connection (`"reconnecting"`) shows the banner —
 *  the initial `"connecting"` state (before the first connection ever
 *  succeeds) is not a reconnect and stays silent. */
export function ReconnectingBanner({
  connectionStatus,
  className,
}: {
  connectionStatus: RunStreamState["connectionStatus"];
  className?: string;
}) {
  const blocked = useNetworkBlocked();
  if (connectionStatus !== "reconnecting" && !blocked) return null;
  return <ReconnectingContent className={className} />;
}

/**
 * The reconnecting line: it takes the run status
 * bar's frame, so it starts after the rail and never runs under it: one line
 * at Meta size with the bar's 10 px vertical padding, its words where the
 * bar's words start (after the mark's column), on the Yellow Tint with a
 * Yellow hairline under it. Exported for the bar itself,
 * which shows it in place of its words while the stream reconnects.
 */
export function ReconnectingContent({ className }: { className?: string }) {
  const [stale, setStale] = useState(false);
  // One notice at a time: a block first, then the reconnect.
  const blocked = useNetworkBlocked();

  useEffect(() => {
    const timer = window.setTimeout(() => setStale(true), 30_000);
    return () => window.clearTimeout(timer);
  }, []);

  return (
    <div
      role="status"
      className={cn(
        "border-b border-yellow bg-yellow-tint py-2.5 pr-6 pl-[46px] text-meta leading-[1.55rem] text-navy max-md:pr-4 max-md:pl-[38px]",
        className,
      )}
    >
      {blocked
        ? BLOCKED_CONNECTION_LINE
        : `Reconnecting to live updates…${stale ? " Updates may be stale." : ""}`}
    </div>
  );
}
