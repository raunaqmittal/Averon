// The parts of the API's ProcurementDecisionPacket that the request page shows.
import { Detail } from "./Workspace";

export interface Packet {
  reviewer_note?: string | null;
  human_edited?: boolean;
  original_quantity?: number | null;
  original_total_usd?: number | null;
  missing_fields?: string[];
  clarification_questions?: string[];
  degraded_tools?: string[];
  ers?: {
    composite: number; s_ret: number; s_tool: number; s_det: number; s_ground: number; s_schema: number;
  } | null;
}

const percent = (value: number) => `${Math.round(value * 100)}%`;

/** How the execution score is made up. It does not predict approval or measure AI accuracy. */
export function Reliability({ packet }: { packet: Packet }) {
  const { ers, degraded_tools: fallback = [] } = packet;
  if (!ers) return null;
  return <details className="more">
    <summary>Execution reliability · {percent(ers.composite)}</summary>
    <p>A weighted summary of the workflow’s own checks. A rejected request can still score high. It does not measure AI accuracy.</p>
    <Detail label="Policy retrieval">{percent(ers.s_ret)}</Detail>
    <Detail label="Tool results">{percent(ers.s_tool)}</Detail>
    <Detail label="Calculation and budget checks">{percent(ers.s_det)}</Detail>
    <Detail label="Claims supported by evidence">{percent(ers.s_ground)}</Detail>
    <Detail label="Required fields">{percent(ers.s_schema)}</Detail>
    {fallback.length > 0 && <p>A fallback value was used for {fallback.length === 1 ? "one step" : `${fallback.length} steps`}.</p>}
  </details>;
}
