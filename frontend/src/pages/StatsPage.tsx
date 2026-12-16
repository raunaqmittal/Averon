import { getStats } from "../api/client";
import { Detail, Empty, PageHead } from "../components/Workspace";
import { Notice, statusLabel, tiers, useLoad } from "../components/ui";

function Bars({ title, counts, total, label }: {
  title: string; counts: Record<string, number>; total: number; label: (key: string) => string;
}) {
  return (
    <section>
      <div className="bar"><h2>{title}</h2></div>
      {Object.entries(counts).map(([key, count]) => (
        <div className="statrow" key={key}>
          <span>{label(key)}</span>
          <div><i style={{ width: `${(count / total) * 100}%` }} /></div>
          <strong>{count}</strong>
        </div>
      ))}
    </section>
  );
}

/** A measurement, or "Not measured": a missing value is never shown as zero. */
function measure(value: string | null, runs: number) {
  return value === null ? "Not measured" : `${value} · ${runs} ${runs === 1 ? "run" : "runs"}`;
}

/** Reviewers only. */
export default function StatsPage() {
  const { data: stats, loading, error, reload } = useLoad(getStats, []);

  return <>
    <PageHead head="Statistics">
      Counts and averages for the requests in this workspace. These are not benchmark results.
    </PageHead>
    <Notice loading={loading} error={error} onRetry={reload} />
    {stats?.total_runs === 0 &&
      <Empty title="No requests yet">Submit a purchase to see workflow statistics.</Empty>}

    {!loading && !error && stats && stats.total_runs > 0 && (
      <div className="statgrid">
        <div>
          <Bars title="Requests by status" counts={stats.by_status} total={stats.total_runs} label={statusLabel} />
          <Bars title="Risk tier" counts={stats.by_risk_tier} total={stats.total_runs}
                label={key => tiers[key] ?? "Unclassified"} />
        </div>
        <aside>
          <div className="bar"><h2>Workflow measures</h2></div>
          <Detail label="Requests">{stats.total_runs}</Detail>
          <Detail label="Mean execution score">
            {measure(stats.ers.average === null ? null : stats.ers.average.toFixed(2), stats.ers.runs_measured)}
          </Detail>
          <Detail label="Mean elapsed time">
            {measure(stats.latency_ms.average === null ? null : `${(stats.latency_ms.average / 1000).toFixed(1)} s`,
                     stats.latency_ms.runs_measured)}
          </Detail>
          <Detail label="Model tokens">
            {measure(stats.tokens.total === null ? null : stats.tokens.total.toLocaleString(), stats.tokens.runs_measured)}
          </Detail>
          <p>Elapsed time includes waiting for a reviewer. Token counts leave out the verification call. Execution scores describe workflow checks. They do not predict approval or measure AI accuracy.</p>
        </aside>
      </div>
    )}
  </>;
}
