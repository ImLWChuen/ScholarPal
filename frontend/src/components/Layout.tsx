import { Outlet } from "react-router-dom";
import { Navbar } from "./Navbar";
import { useAuth } from "../features/auth/AuthContext";

export function Layout() {
  const { user } = useAuth();

  return (
    <div className="app-container workspace-shell">
      <Navbar user={user} />
      <main className="content-container">
        <Outlet />
      </main>
    </div>
  );
}
