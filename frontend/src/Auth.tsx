import { useState, type FormEvent } from "react";
import { api } from "./api";
import type { User } from "./types";

export function Auth({ onSignedIn }: { onSignedIn: (user: User) => void }) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      onSignedIn(mode === "login" ? await api.login(email, password) : await api.signup(name, email, password));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Something went wrong.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth">
      <section className="auth-card">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">A</span>
          <div>
            <h1>Alumnx Assistant</h1>
            <p>Ask about Alumnx AI Labs programs, or upload your resume to find matching jobs.</p>
          </div>
        </div>
        <div className="tabs" role="tablist">
          <button role="tab" aria-selected={mode === "login"} className={mode === "login" ? "on" : ""} onClick={() => setMode("login")}>Sign in</button>
          <button role="tab" aria-selected={mode === "signup"} className={mode === "signup" ? "on" : ""} onClick={() => setMode("signup")}>Create account</button>
        </div>
        <form onSubmit={submit}>
          {mode === "signup" && (
            <label>
              Your name
              <input name="name" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" required maxLength={80} />
            </label>
          )}
          <label>
            Email
            <input type="email" name="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="email" spellCheck={false} required />
          </label>
          <label>
            Password
            <input type="password" name="password" value={password} onChange={(e) => setPassword(e.target.value)} minLength={mode === "signup" ? 8 : 1} required
              autoComplete={mode === "login" ? "current-password" : "new-password"} />
            {mode === "signup" && <small>At least 8 characters.</small>}
          </label>
          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="primary" disabled={busy} aria-busy={busy}>
            {busy && <span className="spinner" aria-hidden="true" />}
            {mode === "login" ? "Sign in" : "Create account"}
          </button>
        </form>
        <p className="auth-note">Your chats are private to your account. Resumes are analysed and not stored as files.</p>
      </section>
    </main>
  );
}
