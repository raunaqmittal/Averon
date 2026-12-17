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

// The server's risk reasons, in words that need no knowledge of risk tiers.
const wording: [RegExp, string][] = [
  [/^Total (\S+) exceeds Tier 0 limit (\S+)$/, "The total of $1 is over the $2 automatic approval limit"],
  [/^Total (\S+) exceeds Tier 1 limit (\S+)$/, "The total of $1 is over the $2 manager limit"],
  [/^Insufficient budget$/, "The cost center does not have enough budget"],
  [/^Request handles PII data$/, "The purchase involves personal data"],
  [/^Active vs superseded policy conflict detected$/, "The request relies on a policy that has been replaced"],
  [/^Vendor status is 'UNKNOWN'.*$/, "The supplier is not in the registry"],
  [/^Vendor status is .*$/, "The supplier is not approved"],
  [/^Vendor is APPROVED, not PREFERRED.*$/, "Only preferred suppliers qualify for automatic approval"],
  [/^Vendor is blacklisted.*$/, "The supplier is blocked, so no order is allowed"],
  [/^Foreign-currency purchase exceeds (\S+)$/, "Finance must approve foreign-currency purchases over $1"],
  [/^Total could not be computed.*$/, "The total could not be calculated"],
  [/^Computed total failed deterministic verification.*$/, "The total did not pass an independent recalculation, so no order is allowed"],
  [/^Deterministic math\/schema check failed.*$/, "A calculation or budget check failed, so it cannot be approved automatically"],
  [/^Policy retrieval failed.*$/, "The policies could not be searched, so it cannot be approved automatically"],
  [/^Grounding verification failed.*$/, "The AI explanation could not be fully confirmed, so it cannot be approved automatically"],
  [/^Request flagged as a possible prompt injection.*$/, "The text looks like an attempt to mislead the AI, so a person must review it"],
  [/^Prompt-injection screening did not run.*$/, "The safety screening did not run, so it cannot be approved automatically"],
];

/** Reasons as sentences. A reason that is not known here is shown as it is. */
export function plainReasons(reasons: string[]): string {
  return reasons.map(reason => {
    const known = wording.find(([pattern]) => pattern.test(reason));
    return (known ? reason.replace(known[0], known[1]) : reason) + ".";
  }).join(" ");
}
