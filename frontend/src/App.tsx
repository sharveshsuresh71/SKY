import { Navigate, Route, Routes } from "react-router-dom";
import Landing from "./Landing";
import Shell from "./components/Shell";
import Login from "./pages/Login";
import Signup from "./pages/Signup";
import Dashboard from "./pages/Dashboard";
import Websites from "./pages/Websites";
import WebsiteDetail from "./pages/WebsiteDetail";
import Issues from "./pages/Issues";
import Settings from "./pages/Settings";
import Alerts from "./pages/Alerts";
import Team from "./pages/Team";
import Invite from "./pages/Invite";
import Assistant from "./pages/Assistant";
import { useAuth } from "./lib/auth";
import { Loading } from "./components/States";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ReactNode } from "react";

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } });

function Protected({ children }: { children: ReactNode }) {
  const { loading, me } = useAuth();
  if (loading) return <Loading label="Checking your session" />;
  if (!me) return <Navigate to="/login" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/invite" element={<Invite />} />
        <Route path="/app" element={<Protected><Shell /></Protected>}>
          <Route index element={<Dashboard />} />
          <Route path="websites" element={<Websites />} />
          <Route path="assistant" element={<Assistant />} />
          <Route path="websites/:id" element={<WebsiteDetail />} />
          <Route path="issues" element={<Issues />} />
          <Route path="alerts" element={<Alerts />} />
          <Route path="team" element={<Team />} />
          <Route path="settings" element={<Settings />} />
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </QueryClientProvider>
  );
}
