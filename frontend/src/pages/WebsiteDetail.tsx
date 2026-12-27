import { useParams, Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, ApiError, downloadFile } from "../lib/api";
import { Empty, ErrorBox, Loading } from "../components/States";

type Scan = {
  id: string; status: string; created_at: string; health_score: number | null; provisional: boolean; error: string | null;
};
type ScanDetail = {
  id: string; status: string; error: string | null; health_score: number | null; provisional: boolean;
  pages_crawled: number; links_checked: number; broken_links: number;
  score_breakdown: { categories: Record<string, number | null>; provisional: boolean } | null;
  links: { source_url: string; destination_url: string; kind: string; status_code: number | null; classification: string; error: string | null }[];
  coverage?: { full: boolean; truncated: boolean; pages_crawled: number };
  progress?: { pages_checked: number; pages_queued: number; links_checked: number; links_pending: number };
  phase?: string;
  website_profile?: { site_type: string; purpose: string; confidence: string; title: string; meta_description: string; main_headings: string[]; evidence_terms: string[]; note: string } | null;
  issues: { id: string; title: string; severity: string; status: string; affected_url: string; detail: string; recommended_fix: string }[];
};

function UptimeSettings({ siteId }: { siteId: string }) {
  const qc = useQueryClient();
  const [minutes, setMinutes] = useState(60);
  const save = useMutation({
    mutationFn: () => api(`/api/websites/${siteId}`, { method: "PATCH", body: JSON.stringify({ uptime_interval_minutes: minutes }) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["website", siteId] }),
  });
  return (
    <div className="row gap">
      <label>Uptime check interval (minutes)
        <input type="number" min={1} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} />
      </label>
      <button className="btn secondary small" onClick={() => save.mutate()} disabled={save.isPending}>Save interval</button>
      {save.error && <span className="form-error">{(save.error as ApiError).message}</span>}
    </div>
  );
}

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

      {running && (
        <div className="panel" role="status" aria-live="polite">
          <strong>Scanning the full site…</strong>
          <p className="muted small">
            Pages checked {detail.data?.progress?.pages_checked ?? 0}, queued {detail.data?.progress?.pages_queued ?? 0} ·
            links checked {detail.data?.progress?.links_checked ?? 0}, pending {detail.data?.progress?.links_pending ?? 0}.
            Large sites take longer; you can leave this page and come back.
          </p>
        </div>
      )}

      <section className="panel">
        <h2>Monitoring</h2>
        <UptimeSettings siteId={id} />
        <div className="row gap">
          <button className="btn secondary small" onClick={async () => { await api(`/api/websites/${id}/uptime-check`, { method: "POST" }); }}>Check uptime now</button>
          <a className="btn secondary small" href="#" onClick={(e) => { e.preventDefault(); downloadFile(`/api/websites/${id}/report.csv`, `sky-${site.data?.host ?? "site"}.csv`).catch((x) => alert(x.message)); }}>Download CSV</a>
          {latest?.status === "completed" && (
            <a className="btn secondary small" href="#" onClick={(e) => { e.preventDefault(); downloadFile(`/api/scans/${latest.id}/report.pdf`, `sky-report.pdf`).catch((x) => alert(x.message)); }}>Download PDF report</a>
          )}
        </div>
      </section>

      {detail.data?.status === "completed" && (
        <>
          {detail.data.website_profile && (
            <section className="panel">
              <h2>What this website does</h2>
              <div className="row between">
                <strong>{detail.data.website_profile.site_type}</strong>
                <span className="badge">{detail.data.website_profile.confidence} confidence</span>
              </div>
              <p>{detail.data.website_profile.purpose}</p>
              {detail.data.website_profile.title && <p className="muted small">Homepage title: {detail.data.website_profile.title}</p>}
              {detail.data.website_profile.meta_description && <p className="small">{detail.data.website_profile.meta_description}</p>}
              {detail.data.website_profile.main_headings.length > 0 && <p className="muted small">Topics detected: {detail.data.website_profile.main_headings.join(" · ")}</p>}
              <p className="muted small">{detail.data.website_profile.note}</p>
            </section>
          )}
          {detail.data.coverage?.full && (
            <p className="panel small" role="note">
              Full coverage: {detail.data.coverage.pages_crawled} reachable page(s) on this site were checked.
            </p>
          )}
          {detail.data.coverage?.truncated && (
            <p className="panel small" role="note">
              Coverage limit reached at {detail.data.coverage.pages_crawled} page(s), the platform safety ceiling for a single scan.
              Results cover those pages only. Increase `CRAWL_HARD_LIMIT` in the backend deployment if your infrastructure can support a larger scan.
            </p>
          )}
          <section className="panel">
            <h2>Health score {detail.data.health_score ?? "—"}</h2>
            {detail.data.provisional && (
              <p className="muted small">Provisional: some categories were not measured and are excluded from the score.</p>
            )}
            <div className="stat-grid">
              <div className="stat"><span className="muted">Pages crawled</span><strong>{detail.data.pages_crawled.toLocaleString()}</strong></div>
              <div className="stat"><span className="muted">Links checked</span><strong>{detail.data.links_checked.toLocaleString()}</strong></div>
              <div className="stat"><span className="muted">Broken links</span><strong>{detail.data.broken_links.toLocaleString()}</strong></div>
              <div className="stat"><span className="muted">Open issues</span><strong>{detail.data.issues.filter((issue) => issue.status === "open").length}</strong></div>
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
                    <IssueExplanation issueId={i.id} />
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="panel">
            <h2>Links & resources checked</h2>
            {detail.data.links.length === 0 ? <p className="muted">No links were found on the homepage.</p> : (
              <>
              <p className="muted small">Showing up to 200 link destinations in this view. Total links checked for this website in this scan: {detail.data.links_checked.toLocaleString()}.</p>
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
              </>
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


function IssueExplanation({ issueId }: { issueId: string }) {
  const [explanation, setExplanation] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function explain() {
    setBusy(true);
    try {
      const result = await api<{ explanation: string }>(`/api/issues/${issueId}/explain`, { method: "POST" });
      setExplanation(result.explanation);
    } catch (error) {
      setExplanation(error instanceof ApiError ? error.message : "Could not explain this issue.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="stack small">
      {explanation === null ? (
        <button className="btn secondary small" onClick={explain} disabled={busy}>{busy ? "Analyzing…" : "Explain impact and repair"}</button>
      ) : <p className="small">{explanation}</p>}
    </div>
  );
}
