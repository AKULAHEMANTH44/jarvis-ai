import React, { useState } from 'react';
import { Lock, Mail, User, KeyRound, Eye, EyeOff, ArrowRight } from 'lucide-react';
import { platformClient, PlatformUserProfile } from '../../services/platformClient';

interface AuthPortalProps {
  onAuthenticated: (user: PlatformUserProfile) => void;
  onBack?: () => void;
}

type AuthMode = 'LOGIN' | 'REGISTER' | 'RESET';

export const AuthPortal: React.FC<AuthPortalProps> = ({ onAuthenticated, onBack }) => {
  const [authMode, setAuthMode] = useState<AuthMode>('LOGIN');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [resetToken, setResetToken] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [issuedResetToken, setIssuedResetToken] = useState<string | null>(null);
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      if (authMode === 'LOGIN') {
        const res = await platformClient.login(email, password);
        onAuthenticated(res.user);
      } else if (authMode === 'REGISTER') {
        const res = await platformClient.register(email, password, displayName);
        onAuthenticated(res.user);
      } else if (authMode === 'RESET') {
        if (!resetToken.trim()) {
          const res = await platformClient.requestPasswordReset(email);
          if (res.resetToken) {
            setIssuedResetToken(res.resetToken);
            setResetToken(res.resetToken);
          }
          setNotice('If the account exists, a single-use reset token has been generated below.');
        } else {
          await platformClient.confirmPasswordReset(resetToken, newPassword);
          setAuthMode('LOGIN');
          setPassword('');
          setNotice('Password updated and previous sessions revoked. Please sign in.');
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-full w-full flex items-center justify-center p-4 sm:p-6 bg-[#02060c] text-slate-100">
      <div className="w-full max-w-md rounded-xl border border-cyan-500/30 bg-[#050d1a] p-6 sm:p-8 shadow-2xl space-y-6">
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2.5">
              <img src="/jarvis-arc.svg" alt="JARVIS" className="w-6 h-6" />
              <h1 className="font-orbitron font-bold text-lg tracking-wider text-white">
                JARVIS CLOUD
              </h1>
            </div>
            {onBack && (
              <button
                type="button"
                onClick={onBack}
                className="min-h-[44px] px-3 rounded-lg border border-cyan-500/30 text-xs font-mono text-cyan-300 hover:text-white hover:border-cyan-400"
              >
                Command Center
              </button>
            )}
          </div>
          <p className="text-xs font-mono text-slate-400 leading-relaxed">
            Sign in from any browser or mobile device. No local Python setup, model downloads, or API keys required.
          </p>
        </div>

        {/* Mode Switcher */}
        <div className="grid grid-cols-3 gap-1.5 p-1 rounded-lg bg-black/50 border border-cyan-500/20" role="tablist">
          {([
            { id: 'LOGIN', label: 'Sign In' },
            { id: 'REGISTER', label: 'Create' },
            { id: 'RESET', label: 'Reset' }
          ] as const).map((tab) => (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={authMode === tab.id}
              onClick={() => {
                setAuthMode(tab.id);
                setError(null);
                setNotice(null);
              }}
              className={`min-h-[44px] rounded-md text-xs font-orbitron tracking-wider transition-colors ${
                authMode === tab.id
                  ? 'bg-cyan-500/25 text-white border border-cyan-400/60 font-bold'
                  : 'text-slate-400 hover:text-white'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {error && (
          <div role="alert" className="rounded-lg border border-rose-500/50 bg-rose-950/40 p-3 text-xs font-mono text-rose-200">
            {error}
          </div>
        )}
        {notice && (
          <div role="status" className="rounded-lg border border-emerald-500/40 bg-emerald-950/30 p-3 text-xs font-mono text-emerald-200">
            {notice}
            {issuedResetToken && (
              <div className="mt-2 break-all rounded bg-black/60 p-2 text-[11px] text-cyan-200">
                Single-use reset token: {issuedResetToken}
              </div>
            )}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {authMode === 'REGISTER' && (
            <label className="block space-y-1.5">
              <span className="text-xs font-mono text-slate-300">Display Name</span>
              <div className="relative flex items-center">
                <User className="w-4 h-4 text-cyan-400/70 absolute left-3 pointer-events-none" />
                <input
                  type="text"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  placeholder="Tony Stark"
                  className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 pl-10 pr-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
                />
              </div>
            </label>
          )}

          <label className="block space-y-1.5">
            <span className="text-xs font-mono text-slate-300">Email Address</span>
            <div className="relative flex items-center">
              <Mail className="w-4 h-4 text-cyan-400/70 absolute left-3 pointer-events-none" />
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="operator@domain.com"
                autoComplete="email"
                className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 pl-10 pr-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
              />
            </div>
          </label>

          {authMode !== 'RESET' && (
            <label className="block space-y-1.5">
              <span className="text-xs font-mono text-slate-300">
                Password {authMode === 'REGISTER' ? '(min 8 characters)' : ''}
              </span>
              <div className="relative flex items-center">
                <Lock className="w-4 h-4 text-cyan-400/70 absolute left-3 pointer-events-none" />
                <input
                  type={showPassword ? 'text' : 'password'}
                  required
                  minLength={authMode === 'REGISTER' ? 8 : 1}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter password"
                  autoComplete={authMode === 'LOGIN' ? 'current-password' : 'new-password'}
                  className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 pl-10 pr-12 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((s) => !s)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}
                  className="absolute right-1 min-w-[44px] min-h-[44px] flex items-center justify-center text-slate-400 hover:text-white"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
            </label>
          )}

          {authMode === 'RESET' && (
            <>
              <label className="block space-y-1.5">
                <span className="text-xs font-mono text-slate-300">Reset Token (leave empty to request)</span>
                <div className="relative flex items-center">
                  <KeyRound className="w-4 h-4 text-cyan-400/70 absolute left-3 pointer-events-none" />
                  <input
                    type="text"
                    value={resetToken}
                    onChange={(e) => setResetToken(e.target.value)}
                    placeholder="Paste reset token to confirm"
                    className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 pl-10 pr-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
                  />
                </div>
              </label>
              {resetToken.trim() && (
                <label className="block space-y-1.5">
                  <span className="text-xs font-mono text-slate-300">New Password (min 8 characters)</span>
                  <input
                    type="password"
                    required
                    minLength={8}
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    placeholder="New password"
                    className="w-full min-h-[44px] rounded-lg bg-black/60 border border-cyan-500/30 px-3 text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-400"
                  />
                </label>
              )}
            </>
          )}

          <button
            type="submit"
            disabled={busy}
            className="w-full min-h-[44px] flex items-center justify-center gap-2 rounded-lg bg-cyan-500 hover:bg-cyan-400 disabled:opacity-50 text-slate-950 font-orbitron font-bold text-xs tracking-wider transition-colors"
          >
            <span>
              {busy
                ? 'AUTHENTICATING...'
                : authMode === 'LOGIN'
                ? 'SIGN IN TO JARVIS'
                : authMode === 'REGISTER'
                ? 'CREATE ACCOUNT'
                : resetToken.trim()
                ? 'UPDATE PASSWORD'
                : 'REQUEST RESET TOKEN'}
            </span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>
      </div>
    </div>
  );
};
