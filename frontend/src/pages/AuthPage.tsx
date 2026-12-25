import React, { useEffect, useState } from "react";
import { KeyRound, ShieldCheck, UserPlus } from "lucide-react";
import { api, ApiError } from "../api";
import type { AuthStatus, UserPublic } from "../types";

interface AuthPageProps {
  authStatus: AuthStatus;
  onAuthenticated: (user: UserPublic) => void;
}

export const AuthPage: React.FC<AuthPageProps> = ({ authStatus, onAuthenticated }) => {
  const params = new URLSearchParams(window.location.search);
  const inviteCodeParam = params.get("invite") || "";
  const authErrorParam = params.get("auth_error") || "";

  const [mode, setMode] = useState<"setup" | "login" | "invite">(
    authStatus.needs_setup ? "setup" : inviteCodeParam ? "invite" : "login"
  );
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [inviteCode, setInviteCode] = useState(inviteCodeParam);
  const [inviteInfo, setInviteInfo] = useState<{ role: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(authErrorParam);

  useEffect(() => {
    if (inviteCodeParam) {
      api
        .validateInvite(inviteCodeParam)
        .then((res) => {
          setInviteInfo({ role: res.role });
          setMode("invite");
        })
        .catch(() => {
          setError("This invite link is invalid or has already been used.");
        });
    }
  }, [inviteCodeParam]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      if (mode === "setup") {
        const res = await api.setupAdmin({
          username,
          password,
          display_name: displayName || username,
          email: email || undefined,
        });
        onAuthenticated(res.user);
      } else if (mode === "invite") {
        const res = await api.registerInvite({
          invite_code: inviteCode,
          username,
          password,
          display_name: displayName || username,
          email: email || undefined,
        });
        window.history.replaceState({}, "", "/");
        onAuthenticated(res.user);
      } else {
        const res = await api.login({ username, password });
        onAuthenticated(res.user);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Authentication failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-[100dvh] xc-bg flex items-center justify-center px-4 pt-[calc(1rem+var(--xc-safe-top)+var(--xc-safe-top-extra))] pb-[calc(1rem+var(--xc-safe-bottom))]">
      <div className="w-full max-w-md rounded-2xl border xc-border xc-elevated p-7 shadow-2xl">
        <div className="flex items-center gap-3 mb-6">
          <div className="w-11 h-11 rounded-xl bg-[#1d9bf0]/15 border border-[#1d9bf0]/30 flex items-center justify-center">
            <svg viewBox="0 0 24 24" className="w-6 h-6 fill-[#1d9bf0]">
              <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
            </svg>
          </div>
          <div>
            <h1 className="text-xl font-extrabold xc-text">Clean-X</h1>
            <p className="text-xs xc-muted">Self-hosted X browser powered by TypeSafe Jev</p>
          </div>
        </div>

        {error && (
          <div className="mb-4 px-3.5 py-2.5 rounded-xl bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
            {error}
          </div>
        )}

        {/* OIDC SSO Button */}
        {authStatus.oidc_enabled && mode !== "setup" && (
          <div className="mb-5">
            <a
              href="/api/auth/oidc/login"
              className="w-full py-2.5 px-4 rounded-full bg-[#1d9bf0] hover:bg-[#1a8cd8] text-white font-bold text-sm flex items-center justify-center gap-2 transition"
            >
              <ShieldCheck className="w-4 h-4" />
              <span>Sign in with {authStatus.oidc_display_name}</span>
            </a>
            {authStatus.local_auth_enabled && (
              <div className="relative my-5 flex items-center">
                <div className="flex-1 border-t xc-border" />
                <span className="px-3 text-xs xc-muted">or local account</span>
                <div className="flex-1 border-t xc-border" />
              </div>
            )}
          </div>
        )}

        {authStatus.local_auth_enabled && (
          <form onSubmit={handleSubmit} className="flex flex-col gap-3.5">
            <div className="mb-1">
              <h2 className="text-base font-bold xc-text flex items-center gap-2">
                {mode === "setup" ? (
                  <>
                    <KeyRound className="w-4 h-4 text-[#1d9bf0]" />
                    First-Run Admin Setup
                  </>
                ) : mode === "invite" ? (
                  <>
                    <UserPlus className="w-4 h-4 text-[#1d9bf0]" />
                    Accept Household Invite
                  </>
                ) : (
                  "Sign in"
                )}
              </h2>
              {mode === "setup" && (
                <p className="text-xs xc-muted mt-1">
                  Create the primary household administrator account to get started.
                </p>
              )}
              {mode === "invite" && inviteInfo && (
                <p className="text-xs text-emerald-400 mt-1">
                  Valid invite link (role: <strong>{inviteInfo.role}</strong>)
                </p>
              )}
            </div>

            {mode === "invite" && !inviteCodeParam && (
              <div>
                <label className="block text-xs font-semibold xc-muted mb-1">Invite Code</label>
                <input
                  type="text"
                  required
                  value={inviteCode}
                  onChange={(e) => setInviteCode(e.target.value)}
                  className="w-full px-3.5 py-2.5 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">
                {mode === "login" ? "Username or Email" : "Username"}
              </label>
              <input
                type="text"
                required
                autoFocus
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="alex"
                className="w-full px-3.5 py-2.5 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>

            {(mode === "setup" || mode === "invite") && (
              <>
                <div>
                  <label className="block text-xs font-semibold xc-muted mb-1">Display Name</label>
                  <input
                    type="text"
                    value={displayName}
                    onChange={(e) => setDisplayName(e.target.value)}
                    placeholder="Alex"
                    className="w-full px-3.5 py-2.5 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold xc-muted mb-1">Email (optional)</label>
                  <input
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="alex@example.com"
                    className="w-full px-3.5 py-2.5 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
                  />
                </div>
              </>
            )}

            <div>
              <label className="block text-xs font-semibold xc-muted mb-1">Password</label>
              <input
                type="password"
                required
                minLength={mode === "login" ? 1 : 8}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "login" ? "••••••••" : "At least 8 characters"}
                className="w-full px-3.5 py-2.5 rounded-xl xc-bg border xc-border text-sm xc-text focus:outline-none focus:border-[#1d9bf0]"
              />
            </div>

            <button
              type="submit"
              disabled={busy}
              className="mt-2 w-full py-2.5 rounded-full bg-[var(--text-primary)] text-[var(--bg-primary)] font-extrabold text-sm hover:opacity-90 disabled:opacity-50 transition cursor-pointer"
            >
              {busy
                ? "Please wait…"
                : mode === "setup"
                  ? "Create Admin Account"
                  : mode === "invite"
                    ? "Create Account"
                    : "Sign In"}
            </button>

            {!authStatus.needs_setup && (
              <div className="pt-2 text-center">
                {mode === "login" ? (
                  <button
                    type="button"
                    onClick={() => setMode("invite")}
                    className="text-xs text-[#1d9bf0] hover:underline cursor-pointer"
                  >
                    Have a household invite code? Register here
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => setMode("login")}
                    className="text-xs text-[#1d9bf0] hover:underline cursor-pointer"
                  >
                    Back to Sign In
                  </button>
                )}
              </div>
            )}
          </form>
        )}

        {!authStatus.local_auth_enabled && !authStatus.oidc_enabled && (
          <p className="text-xs xc-muted text-center">
            No interactive login provider is enabled. Authenticate through your reverse proxy.
          </p>
        )}
      </div>
    </div>
  );
};
