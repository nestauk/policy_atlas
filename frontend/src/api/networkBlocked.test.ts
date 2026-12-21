import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { noteRefusal, resetNetworkBlocked, useNetworkBlocked } from "./networkBlocked";

afterEach(() => resetNetworkBlocked());

describe("a 429 answer", () => {
  it("is the API's own refusal when its body names one of the API's codes", async () => {
    const blocked = renderHook(() => useNetworkBlocked());
    const answer = new Response(JSON.stringify({ error: { code: "chat_capacity" } }), { status: 429 });
    await act(async () => expect(await noteRefusal(answer)).toBe("chat_capacity"));
    expect(blocked.result.current).toBe(false);
  });

  it("is the firewall's block when its body is not the API's", async () => {
    const blocked = renderHook(() => useNetworkBlocked());
    await act(async () => expect(await noteRefusal(new Response("Too many requests", { status: 429 }))).toBeUndefined());
    expect(blocked.result.current).toBe(true);
  });
});
