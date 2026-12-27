import { FormEvent, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Site = {
  id: string; url: string; host: string; name: string; latest_score: number | null;
  latest_scan_status: string | null; latest_scan_at: string | null; open_issues: number;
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
        <div className="table-wrap">
          <table>
            <thead>
              <tr><th>Website</th><th>Latest score</th><th>Open issues</th><th>Last scan</th></tr>
            </thead>
            <tbody>
              {q.data.map((s) => (
                <tr key={s.id}>
                  <td><Link to={`/app/websites/${s.id}`}>{s.name || s.host}</Link><div className="muted small">{s.url}</div></td>
                  <td>{s.latest_score ?? <span className="muted">Not scanned</span>}</td>
                  <td>{s.open_issues}</td>
                  <td>{s.latest_scan_at ? new Date(s.latest_scan_at).toLocaleString() : <span className="muted">—</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
