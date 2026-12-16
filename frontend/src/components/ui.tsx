// Small pieces shared by every page: status chips, the loading / error / empty
// notice, and a hook that loads data from the API.
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { Icon, type IconName } from "./Icon";

export function StatusChip({ status }: { status: string }) {
  const cls =
    status === "COMPLETED" ? "chip-approved"
    : status === "REJECTED" || status === "FAILED" ? "chip-rejected"
    : status === "AWAITING_APPROVAL" || status === "AWAITING_CLARIFICATION" ? "chip-waiting"
    : "chip-running";
  return <span className={`chip ${cls}`}>{status.replace(/_/g, " ")}</span>;
}

export function TierChip({ tier }: { tier: string | null | undefined }) {
  if (!tier) return null;
  const cls = tier === "TIER_0" ? "chip-tier0" : tier === "TIER_1" ? "chip-tier1" : "chip-tier2";
  return <span className={`chip ${cls}`}>{tier.replace("_", " ")}</span>;
}

// Plain-language status: label, icon and colour for each workflow status.
const states: Record<string, [string, IconName | null, string]> = {
  RUNNING: ["Checking", null, ""],
  AWAITING_APPROVAL: ["Needs review", "time", "pending"],
  AWAITING_CLARIFICATION: ["Needs details", "info", "pending"],
  COMPLETED: ["Order created", "circle", ""],
  REJECTED: ["Rejected", "close", "rejected"],
  FAILED: ["Failed", "info", "rejected"],
};
export const tiers: Record<string, string> = { TIER_0: "Automatic", TIER_1: "Manager", TIER_2: "Finance" };

export function statusLabel(status: string) {
  return states[status]?.[0] ?? status.replace(/_/g, " ").toLowerCase();
}

/** A status badge. `reviewer` names who must act on a request that awaits approval. */
export function State({ status, reviewer }: { status: string; reviewer?: string | null }) {
  const [, icon, tone] = states[status] ?? ["", "info", ""];
  const waiting = status === "AWAITING_APPROVAL" && reviewer;
  return <span className={`state ${tone}`}>
    {icon ? <Icon name={icon} size={14} /> : <i />}
    {waiting ? `${reviewer} review` : statusLabel(status)}
  </span>;
}

/** Shows "Loading…", an error with a retry button, or an empty message — else nothing. */
export function Notice(props: {
  loading: boolean;
  error: string | null;
  empty?: string | false; // text to show when there is nothing to list
  onRetry?: () => void;
}) {
  if (props.loading) return <p className="spinner">Loading…</p>;
  if (props.error) {
    return (
      <p className="error-msg">
        {props.error}{" "}
        {props.onRetry && (
          <button className="btn-link" onClick={props.onRetry}>Try again</button>
        )}
      </p>
    );
  }
  if (props.empty) return <p className="empty-msg">{props.empty}</p>;
  return null;
}

/** Run `loader` now and whenever `deps` change. reload() runs it again. */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setData(await loader());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, deps);

  useEffect(() => {
    reload();
  }, [reload]);

  return { data, loading, error, reload };
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString();
}

/** "17 Dec, 04:30" for list rows. */
export function shortDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined,
    { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Display only. Amounts are calculated on the server. */
export function usd(value: string | number | null): string {
  return value === null ? "—"
    : new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(Number(value));
}
