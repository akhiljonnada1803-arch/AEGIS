import React, { FormEvent, useState } from "react";
import { Eye, EyeOff, LockKeyhole, ShieldCheck } from "lucide-react";
import { useAegisStore } from "../store/useAegisStore";

export const LoginPage: React.FC = () => {
  const login = useAegisStore((s) => s.login);
  const authError = useAegisStore((s) => s.authError);
  const theme = useAegisStore((s) => s.theme);
  const palette = useAegisStore((s) => s.palette);

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    setSubmitting(true);
    await login(username, password);
    setSubmitting(false);
  };

  return (
    <main className="cb auth-screen relative isolate overflow-hidden" data-theme={theme} data-palette={palette}>
      <div className="cb-mesh pointer-events-none fixed inset-0 -z-10 overflow-hidden" aria-hidden="true">
        <i />
        <i />
        <i />
      </div>
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-brand">
          <div className="auth-mark" aria-hidden="true">
            <ShieldCheck size={24} />
          </div>
          <div>
            <strong>AEGIS 2.0</strong>
            <span>INCIDENT RESPONSE COMMAND</span>
          </div>
        </div>
        <div className="auth-divider" />
        <div className="auth-intro">
          <span className="auth-eyebrow">
            <LockKeyhole size={13} aria-hidden="true" /> SECURE OPERATOR ACCESS
          </span>
          <h1 id="auth-title">Welcome back.</h1>
          <p>Authenticate to access incident intelligence and human approval controls.</p>
        </div>
        <form className="auth-form" onSubmit={handleSubmit}>
          <label htmlFor="operator-username">Operator username</label>
          <input
            id="operator-username"
            name="username"
            autoComplete="username"
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            required
            maxLength={80}
            autoFocus
          />
          <label htmlFor="operator-password">Password</label>
          <div className="auth-password-wrap">
            <input
              id="operator-password"
              name="password"
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              required
              maxLength={256}
            />
            <button
              type="button"
              aria-label={showPassword ? "Hide password" : "Show password"}
              onClick={() => setShowPassword((v) => !v)}
            >
              {showPassword ? <EyeOff size={17} aria-hidden="true" /> : <Eye size={17} aria-hidden="true" />}
            </button>
          </div>
          {authError && (
            <div className="auth-error" role="alert">
              {authError}
            </div>
          )}
          <button className="auth-submit" type="submit" disabled={submitting || !username.trim() || !password}>
            {submitting ? "AUTHENTICATING..." : "AUTHENTICATE"}
          </button>
        </form>
        <p className="auth-footnote">
          Access is restricted to provisioned AEGIS operators. Contact your administrator if you need an account.
        </p>
      </section>
      <div className="auth-screen-footer">AEGIS SECURITY • SESSION PROTECTED • HUMAN-IN-THE-LOOP</div>
    </main>
  );
};
