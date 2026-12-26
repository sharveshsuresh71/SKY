import { useState, useEffect } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { Empty, ErrorBox, Loading } from "../components/States";

type Note = { id: string; kind: string; title: string; body: string; emailed: boolean; read: boolean; created_at: string };
type Prefs = { email_enabled: boolean; alerts_enabled: boolean; weekly_summary: boolean; min_severity: string };

export default function Alerts() {
  const { org } = useAuth();
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ["notifications", org?.id],
    queryFn: () => api<Note[]>(`/api/notifications?org_id=${org!.id}`),
    enabled: !!org,
  });
  const prefs = useQuery({ queryKey: ["prefs"], queryFn: () => api<Prefs>("/api/notifications/preferences") });
  const [draft, setDraft] = useState<Prefs | null>(null);
  useEffect(() => { if (prefs.data && !draft) setDraft(prefs.data); }, [prefs.data, draft]);

  const save = useMutation({
    mutationFn: (p: Prefs) => api<Prefs>("/api/notifications/preferences", { method: "PUT", body: JSON.stringify(p) }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["prefs"] }),
  });
  const read = useMutation({
    mutationFn: (id: string) => api(`/api/notifications/${id}/read`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  return (
    <div className="stack">
      <h1>Alerts</h1>
      <section className="panel">
        <h2>Notification settings</h2>
        {!draft ? <Loading label="Loading settings" /> : (
          <form className="stack" onSubmit={(e) => { e.preventDefault(); save.mutate(draft); }}>
            <label className="row"><input type="checkbox" checked={draft.alerts_enabled} onChange={(e) => setDraft({ ...draft, alerts_enabled: e.target.checked })} /> In-app and email alerts</label>
            <label className="row"><input type="checkbox" checked={draft.email_enabled} onChange={(e) => setDraft({ ...draft, email_enabled: e.target.checked })} /> Send email</label>
            <label className="row"><input type="checkbox" checked={draft.weekly_summary} onChange={(e) => setDraft({ ...draft, weekly_summary: e.target.checked })} /> Weekly summary</label>
            <label>Alert me for issues at or above
              <select value={draft.min_severity} onChange={(e) => setDraft({ ...draft, min_severity: e.target.value })}>
                <option value="critical">Critical</option><option value="high">High</option>
                <option value="medium">Medium</option><option value="low">Low</option>
              </select>
            </label>
            <div><button className="btn primary" disabled={save.isPending}>{save.isPending ? "Saving…" : "Save settings"}</button>
              {save.isSuccess && <span className="muted small"> Saved.</span>}</div>
            {save.error && <p className="form-error" role="alert">{(save.error as ApiError).message}</p>}
          </form>
        )}
      </section>

      {list.isLoading && <Loading label="Loading alerts" />}
      {list.isError && <ErrorBox message={(list.error as ApiError).message} onRetry={() => list.refetch()} />}
      {list.data && list.data.length === 0 && <Empty title="No alerts yet"><p className="muted">You will see downtime, SSL and critical issue alerts here.</p></Empty>}
      {list.data && list.data.length > 0 && (
        <ul className="issues">
          {list.data.map((n) => (
            <li key={n.id} style={{ opacity: n.read ? 0.6 : 1 }}>
              <div className="row between"><strong>{n.title}</strong><span className="muted small">{new Date(n.created_at).toLocaleString()}</span></div>
              <p className="small" style={{ whiteSpace: "pre-line" }}>{n.body}</p>
              {!n.read && <button className="btn secondary small" onClick={() => read.mutate(n.id)}>Mark read</button>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
