// Small pieces shared by every page: status badges, the loading / error / empty
// notice, and a hook that loads data from the API.
import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "../api/client";
import { Icon, type IconName } from "./Icon";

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

/** "MANAGER" → "Manager" */
export function roleName(role: string | null | undefined) {
  return role ? role[0] + role.slice(1).toLowerCase() : "a reviewer";
}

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
          <button className="link" onClick={props.onRetry}>Try again</button>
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

/** A price in the request's own currency. An unknown currency stays unknown. */
export function price(value: number | null, currency: string | null): string {
  if (value === null) return "—";
  try {
    return new Intl.NumberFormat("en-US", { style: "currency", currency: currency ?? "" }).format(value);
  } catch {
    return `${value}${currency ? " " + currency : ""}`;
  }
}
