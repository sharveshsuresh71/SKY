import { FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Site = {
  id: string; url: string; host: string; name: string; latest_score: number | null;
  latest_scan_status: string | null; latest_scan_at: string | null; open_issues: number;
  pages_crawled: number; links_checked: number; broken_links: number; health_status: string;
};

export default function Websites() {
  const { org } = useAuth();
  const [params, setParams] = useSearchParams();
  const [showForm, setShowForm] = useState(params.get("new") === "1");
  const qc = useQueryClient();
  const [bulkMessage, setBulkMessage] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["websites", org?.id],
    queryFn: () => api<Site[]>(`/api/websites?org_id=${org!.id}`),
    enabled: !!org,
  });

  const add = useMutation({
    mutationFn: (payload: { url: string; name: string }) =>
      api<Site>(`/api/websites?org_id=${org!.id}`, { method: "POST", body: JSON.stringify(payload) }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["websites"] });
      setShowForm(false);
      setParams({});
    },
  });

  const scanAll = useMutation({
    mutationFn: async () => {
      const sites = q.data ?? [];
      let started = 0;
      let failed = 0;
      // Queue in small batches so a large workspace does not flood the API/worker.
      for (let i = 0; i < sites.length; i += 3) {
        const batch = sites.slice(i, i + 3);
        const results = await Promise.allSettled(batch.map((site) =>
          api<{ scan_id: string }>(`/api/websites/${site.id}/scan`, { method: "POST" })
        ));
        started += results.filter((r) => r.status === "fulfilled").length;
        failed += results.length - results.filter((r) => r.status === "fulfilled").length;
      }
      return { started, failed };
    },
    onSuccess: ({ started, failed }) => {
      setBulkMessage(`Scan requests sent for ${started} website(s)${failed ? `; ${failed} could not be queued` : ""}.`);
      qc.invalidateQueries({ queryKey: ["websites"] });
    },
    onError: (error) => setBulkMessage(error instanceof Error ? error.message : "Could not start scans."),
  });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    add.mutate({ url: String(f.get("url") ?? ""), name: String(f.get("name") ?? "") });
  }

  return (
    <div className="stack">
      <div className="row between">
        <h1>Websites</h1>
        <div className="row gap">
          {q.data && q.data.length > 0 && <button className="btn secondary" onClick={() => { setBulkMessage(null); scanAll.mutate(); }} disabled={scanAll.isPending}>{scanAll.isPending ? "Queueing scans…" : "Scan all websites"}</button>}
          <button className="btn primary" onClick={() => setShowForm((v) => !v)}>{showForm ? "Cancel" : "Add website"}</button>
        </div>
      </div>
      {bulkMessage && <p className="muted small" role="status">{bulkMessage}</p>}

      {showForm && (
        <form className="panel form-inline" onSubmit={submit}>
          <label>Website address<input name="url" placeholder="example.com" required /></label>
          <label>Name (optional)<input name="name" placeholder="Marketing site" /></label>
          <button className="btn primary" disabled={add.isPending}>{add.isPending ? "Checking address…" : "Add website"}</button>
          {add.error && <p className="form-error" role="alert">{(add.error as ApiError).message}</p>}
          <p className="muted small">Monitor as many websites as you need. Add only sites you own or are authorized to monitor; private and internal addresses are blocked.</p>
        </form>
      )}

      {q.isLoading && <Loading label="Loading websites" />}
      {q.isError && <ErrorBox message={(q.error as Error).message} onRetry={() => q.refetch()} />}
      {q.data && q.data.length === 0 && (
        <Empty title="No websites yet">
          <p className="muted">Add your first website and SKY will scan it.</p>
        </Empty>
      )}
      {q.data && q.data.length > 0 && (
        <div className="site-grid">
          {q.data.map((s) => (
            <article className="site-card" key={s.id}>
              <div className="row between">
                <div className="site-heading">
                  <Link to={`/app/websites/${s.id}`}><strong>{s.name || s.host}</strong></Link>
                  <span className="muted small">{s.url}</span>
                </div>
                <span className={`badge ${s.health_status === "healthy" ? "low" : s.health_status === "warning" ? "medium" : s.health_status === "critical" ? "critical" : "informational"}`}>
                  {s.health_status === "not_scanned" ? "Not scanned" : s.health_status}
                </span>
              </div>
              <div className="site-score-row">
                <div><span className="muted small">Health score</span><strong className="site-score">{s.latest_score ?? "—"}<small>/100</small></strong></div>
                <div><span className="muted small">Open issues</span><strong className="site-metric">{s.open_issues}</strong></div>
                <div><span className="muted small">Broken links</span><strong className="site-metric">{s.broken_links}</strong></div>
              </div>
              <div className="site-coverage">
                <span>{s.pages_crawled.toLocaleString()} pages crawled</span>
                <span>{s.links_checked.toLocaleString()} links checked</span>
              </div>
              <div className="row between site-footer">
                <span className="muted small">{s.latest_scan_status === "queued" || s.latest_scan_status === "running" ? `Scan ${s.latest_scan_status}` : s.latest_scan_at ? `Last scan ${new Date(s.latest_scan_at).toLocaleString()}` : "No scan completed yet"}</span>
                <Link className="btn secondary small" to={`/app/websites/${s.id}`}>View website health</Link>
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
