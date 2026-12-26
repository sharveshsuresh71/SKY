import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { api, ApiError } from "../lib/api";
import { useAuth } from "../lib/auth";

export default function Invite() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const { me, refresh, setOrgId } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function accept() {
    setBusy(true);
    setError(null);
    try {
      const data = await api<{ organization_id: string }>("/api/invitations/accept", { method: "POST", body: JSON.stringify({ token }) });
      await refresh();
      setOrgId(data.organization_id);
      navigate("/app");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not accept the invitation.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auth-page">
      <div className="auth-card">
        <h1>Join a workspace</h1>
        {!token && <p className="form-error">This link is missing its invitation token.</p>}
        {token && !me && (
          <p>Sign in or create an account with the invited email address to accept. <Link to={`/login`}>Sign in</Link> · <Link to="/signup">Create account</Link></p>
        )}
        {token && me && <button className="btn primary" onClick={accept} disabled={busy}>{busy ? "Joining…" : "Accept invitation"}</button>}
        {error && <p className="form-error" role="alert">{error}</p>}
      </div>
    </div>
  );
}
