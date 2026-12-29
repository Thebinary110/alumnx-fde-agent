import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { Auth } from "./Auth";
import { ChatApp } from "./Chat";
import { Dashboard } from "./Dashboard";
import type { User } from "./types";

type Route = { view: "chat"; chatId: string | null } | { view: "dashboard" };

function readRoute(): Route {
  const hash = window.location.hash.replace(/^#\/?/, "");
  if (hash === "dashboard") return { view: "dashboard" };
  const chat = /^c\/([\w-]+)$/.exec(hash);
  return { view: "chat", chatId: chat ? chat[1] : null };
}

export function App() {
  const [user, setUser] = useState<User | null | undefined>(undefined); // undefined = still checking
  const [route, setRoute] = useState<Route>(readRoute);

  useEffect(() => {
    api.me().then(setUser).catch(() => setUser(null));
    const onHash = () => setRoute(readRoute());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    document.title = route.view === "dashboard" ? "Analytics | Alumnx Assistant" : "Alumnx Assistant";
  }, [route.view]);

  /** `replace` swaps the current history entry, for redirects the Back button should skip. */
  const go = useCallback((hash: string, replace = false) => {
    if (replace) window.history.replaceState(null, "", hash || window.location.pathname);
    else window.location.hash = hash;
    setRoute(readRoute());
  }, []);
  const openChat = useCallback((id: string | null, replace = false) => go(id ? `#/c/${id}` : "#/", replace), [go]);

  const signOut = async () => {
    await api.logout().catch(() => undefined);
    setUser(null);
    go("#/", true);
  };

  if (user === undefined) return <div className="splash" role="status">Loading…</div>;
  if (user === null) return <Auth onSignedIn={setUser} />;
  if (route.view === "dashboard" && user.role === "admin") return <Dashboard onBack={() => go("#/")} />;
  return (
    <ChatApp user={user} onUser={setUser} onSignOut={signOut} onDashboard={() => go("#/dashboard")}
      activeId={route.view === "chat" ? route.chatId : null} onOpen={openChat} />
  );
}
