import { listDocuments } from "../api/client";
import { Notice, useLoad } from "../components/ui";

/** The policy documents the agent retrieves from (metadata only). */
export default function PoliciesPage() {
  const { data, loading, error, reload } = useLoad(listDocuments, []);
  const documents = data ?? [];

  return (
    <div className="card">
      <h2>Policies</h2>
      <Notice loading={loading} error={error} onRetry={reload}
              empty={documents.length === 0 && "No policy documents have been ingested."} />

      {!loading && !error && documents.length > 0 && (
        <table className="table">
          <thead>
            <tr><th>Document</th><th>Type</th><th>Version</th><th>Status</th><th>Effective</th></tr>
          </thead>
          <tbody>
            {documents.map((d) => (
              <tr key={`${d.doc_key}-${d.version}`}>
                <td>{d.title}</td>
                <td>{d.doc_type.replace(/_/g, " ")}</td>
                <td>{d.version}</td>
                <td>
                  <span className={`chip ${d.status === "ACTIVE" ? "chip-approved" : "chip-rejected"}`}>
                    {d.status}
                  </span>
                </td>
                <td>{d.effective_date ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
