import { Chip } from "../../../ui/brand/Chip";
import { actorLabel } from "./labsRead";

/** A person or an agent, as a labelled chip: agents in blue, people plain. */
export function ActorBadge({ agent }: { agent: string | null | undefined }) {
  const isAgent = agent !== null && agent !== undefined && agent !== "";
  return (
    <Chip tone={isAgent ? "blue" : "soft"}>
      {isAgent ? `Agent: ${actorLabel(agent)}` : "Person"}
    </Chip>
  );
}
