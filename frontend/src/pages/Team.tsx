import { FormEvent, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { ErrorBox, Loading } from "../components/States";

type Members = {
  members: { user_id: string; email: string; name: string; role: string }[];
  pending_invitations: { id: string; email: string; role: string; expires_at: string }[];
};

export default function Team() {
  const { org } = useAuth();
  const qc = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const q = useQuery({
    queryKey: ["members", org?.id],
    queryFn: () => api<Members>(`/api/members?org_id=${org!.id}`),
    enabled: !!org,
  });
  const plan = useQuery({ queryKey: ["plan", org?.id], queryFn: () => api<{ plan: string; limits: { members: number } ; usage: { members: number } }>(`/api/plan?org_id=${org!.id}`), enabled: !!org });
  const canManage = org?.role === "owner" || org?.role === "admin";

  const invite = useMutation({
    mutationFn: (p: { email: string; role: string }) =>
      api(`/api/invitations?org_id=${org!.id}`, { method: "POST", body: JSON.stringify(p) }),
    onSuccess: () => { setNotice("Invitation sent."); qc.invalidateQueries({ queryKey: ["members"] }); },
  });
  const remove = useMutation({
    mutationFn: (userId: string) => api(`/api/members/${userId}?org_id=${org!.id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["members"] }),
  });

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    setNotice(null);
    const f = new FormData(e.currentTarget);
    invite.mutate({ email: String(f.get("email")), role: String(f.get("role")) });
  }

  return (
    <div className="stack">
      <h1>Team</h1>
      {plan.data && (
        <p className="muted">{plan.data.usage.members} of {plan.data.limits.members} members used on the {plan.data.plan} plan.</p>
      )}
      {canManage && (
        <form className="panel form-inline" onSubmit={submit}>
          <label>Email<input name="email" type="email" required /></label>
          <label>Role
            <select name="role" defaultValue="developer">
              <option value="developer">Developer</option><option value="admin">Admin</option><option value="viewer">Viewer</option>
            </select>
          </label>
          <button className="btn primary" disabled={invite.isPending}>{invite.isPending ? "Sending…" : "Send invitation"}</button>
          {notice && <p className="muted small">{notice}</p>}
          {invite.error && <p className="form-error" role="alert">{(invite.error as ApiError).message}</p>}
        </form>
      )}
      {q.isLoading && <Loading label="Loading team" />}
      {q.isError && <ErrorBox message={(q.error as ApiError).message} onRetry={() => q.refetch()} />}
      {q.data && (
        <div className="table-wrap">
          <table>
            <thead><tr><th>Member</th><th>Role</th><th /></tr></thead>
            <tbody>
              {q.data.members.map((m) => (
                <tr key={m.user_id}>
                  <td>{m.name || m.email}<div className="muted small">{m.email}</div></td>
                  <td>{m.role}</td>
                  <td>{canManage && m.role !== "owner" && (
                    <button className="btn secondary small" onClick={() => remove.mutate(m.user_id)}>Remove</button>)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {q.data && q.data.pending_invitations.length > 0 && (
        <section className="panel">
          <h2>Pending invitations</h2>
          <ul className="list">{q.data.pending_invitations.map((i) => (
            <li key={i.id}>{i.email} <span className="muted">as {i.role}, expires {new Date(i.expires_at).toLocaleDateString()}</span></li>))}
          </ul>
        </section>
      )}
    </div>
  );
}
