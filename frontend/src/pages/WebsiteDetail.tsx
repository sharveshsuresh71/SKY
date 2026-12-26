import { useParams, Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, ApiError } from "../lib/api";
import { Empty, ErrorBox, Loading } from "../components/States";

type Scan = {
  id: string; status: string; created_at: string; health_score: number | null; provisional: boolean; error: string | null;
};
type ScanDetail = {
  id: string; status: string; error: string | null; health_score: number | null; provisional: boolean;
  score_breakdown: { categories: Record<string, number | null>; provisional: boolean } | null;
  links: { source_url: string; destination_url: string; kind: string; status_code: number | null; classification: string; error: string | null }[];
  issues: { id: string; title: string; severity: string; status: string; affected_url: string; detail: string; recommended_fix: string }[];
};

const CATEGORY_LABELS: Record<string, string> = {
  availability: "Availability", links_http: "Links & HTTP", ssl_security: "SSL & security",
  performance: "Performance", seo: "SEO & metadata",
};

export default function WebsiteDetail() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const [scanId, setScanId] = useState<string | null>(null);
  const site = useQuery({ queryKey: ["website", id], queryFn: () => api<{ name: string; url: string; host: string }>(`/api/websites/${id}`) });
  const scans = useQuery({ queryKey: ["scans", id], queryFn: () => api<Scan[]>(`/api/websites/${id}/scans`) });
  const latest = scans.data?.[0];
  const detail = useQuery({
    queryKey: ["scan", scanId ?? latest?.id],
    queryFn: () => api<ScanDetail>(`/api/scans/${scanId ?? latest!.id}`),
    enabled: !!(scanId ?? latest?.id),
  });

  const start = useMutation({
    mutationFn: () => api<{ scan_id: string }>(`/api/websites/${id}/scan`, { method: "POST" }),
    onSuccess: (d) => {
      setScanId(d.scan_id);
      qc.invalidateQueries({ queryKey: ["scans", id] });
    },
  });

  const running = detail.data && (detail.data.status === "queued" || detail.data.status === "running");
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => {
      qc.invalidateQueries({ queryKey: ["scan"] });
      qc.invalidateQueries({ queryKey: ["scans", id] });
    }, 2000);
    return () => clearInterval(t);
  }, [running, id, qc]);

  if (site.isLoading) return <Loading label="Loading website" />;
  if (site.isError) return <ErrorBox message={(site.error as ApiError).message} />;

  return (
    <div className="stack">
      <div className="row between">
        <div>
          <h1>{site.data!.name || site.data!.host}</h1>
          <p className="muted">{site.data!.url}</p>
        </div>
        <button className="btn primary" onClick={() => start.mutate()} disabled={start.isPending || !!running}>
          {start.isPending || running ? "Scanning…" : "Run scan"}
        </button>
      </div>
      {start.error && <p className="form-error" role="alert">{(start.error as ApiError).message}</p>}

      {detail.data?.status === "failed" && <ErrorBox message={`The scan failed: ${detail.data.error ?? "unknown error"}`} />}

      {!latest && !scanId && (
        <Empty title="Not scanned yet">
          <p className="muted">Run a scan to check links, SSL, headers and SEO for this site.</p>
        </Empty>
      )}

      {running && <Loading label="Scan in progress" />}

      {detail.data?.status === "completed" && (
        <>
          <section className="panel">
            <h2>Health score {detail.data.health_score ?? "—"}</h2>
            {detail.data.provisional && (
              <p className="muted small">Provisional: some categories were not measured and are excluded from the score.</p>
            )}
            <div className="stat-grid">
              {Object.entries(detail.data.score_breakdown?.categories ?? {}).map(([k, v]) => (
                <div key={k} className="stat">
                  <span className="muted">{CATEGORY_LABELS[k] ?? k}</span>
                  <strong>{v ?? "Not measured"}</strong>
                </div>
              ))}
            </div>
          </section>

          <section className="panel">
            <h2>Issues ({detail.data.issues.length})</h2>
            {detail.data.issues.length === 0 ? <p className="muted">No issues found in this scan.</p> : (
              <ul className="issues">
                {detail.data.issues.map((i) => (
                  <li key={i.id}>
                    <div className="row between">
                      <strong>{i.title}</strong>
                      <span className={`badge ${i.severity}`}>{i.severity}</span>
                    </div>
                    <p className="muted small">{i.affected_url}</p>
                    <p>{i.detail}</p>
                    <p className="small"><em>Suggested fix:</em> {i.recommended_fix}</p>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel">
            <h2>Links & resources checked</h2>
            {detail.data.links.length === 0 ? <p className="muted">No links were found on the homepage.</p> : (
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Destination</th><th>Type</th><th>Status</th><th>Result</th></tr></thead>
                  <tbody>
                    {detail.data.links.slice(0, 200).map((l, idx) => (
                      <tr key={idx}>
                        <td className="break">{l.destination_url}</td>
                        <td>{l.kind}</td>
                        <td>{l.status_code ?? l.error ?? "—"}</td>
                        <td>{l.classification}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}

      {scans.data && scans.data.length > 0 && (
        <section className="panel">
          <h2>Scan history</h2>
          <ul className="list">
            {scans.data.map((s) => (
              <li key={s.id}>
                <button className="link-btn" onClick={() => setScanId(s.id)}>{new Date(s.created_at).toLocaleString()}</button>
                <span>{s.status}</span>
                {s.health_score !== null && <span>score {s.health_score}</span>}
              </li>
            ))}
          </ul>
          <p className="small"><Link to="/app/issues">View all issues</Link></p>
        </section>
      )}
    </div>
  );
}
