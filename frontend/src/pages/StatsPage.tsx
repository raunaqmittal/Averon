import { getStats } from "../api/client";
import { Notice, useLoad } from "../components/ui";

function Counts({ title, counts }: { title: string; counts: Record<string, number> }) {
  return (
    <div>
      <h3 className="section-title">{title}</h3>
      <table className="table">
        <tbody>
          {Object.entries(counts).map(([name, count]) => (
            <tr key={name}><td>{name.replace(/_/g, " ")}</td><td>{count}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A measurement, or "not measured" — a missing value is never shown as zero. */
function Measure(props: { label: string; value: string | null; runs: number }) {
  return (
    <div className="tile">
      <div className="tile-label">{props.label}</div>
      <div className="tile-value">{props.value ?? "Not measured"}</div>
      <div className="tile-label">from {props.runs} run{props.runs === 1 ? "" : "s"}</div>
    </div>
  );
}

/** Reviewers only. */
export default function StatsPage() {
  const { data: stats, loading, error, reload } = useLoad(getStats, []);

  return (
    <div className="card">
      <h2>Statistics</h2>
      <Notice loading={loading} error={error} onRetry={reload}
              empty={stats?.total_runs === 0 && "No requests have been submitted yet."} />

      {!loading && !error && stats && stats.total_runs > 0 && (
        <>
          <div className="tiles">
            <div className="tile">
              <div className="tile-label">Requests</div>
              <div className="tile-value">{stats.total_runs}</div>
            </div>
            <Measure label="Average ERS" runs={stats.ers.runs_measured}
                     value={stats.ers.average === null ? null : `${Math.round(stats.ers.average * 100)}%`} />
            <Measure label="Average time" runs={stats.latency_ms.runs_measured}
                     value={stats.latency_ms.average === null ? null
                            : `${(stats.latency_ms.average / 1000).toFixed(1)} s`} />
            <Measure label="Tokens used" runs={stats.tokens.runs_measured}
                     value={stats.tokens.total === null ? null : stats.tokens.total.toLocaleString()} />
          </div>
          <div className="row" style={{ alignItems: "flex-start", marginTop: 20 }}>
            <Counts title="By status" counts={stats.by_status} />
            <Counts title="By risk tier" counts={stats.by_risk_tier} />
          </div>
        </>
      )}
    </div>
  );
}
