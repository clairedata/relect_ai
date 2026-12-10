"use client";

import { useState } from "react";
import { ListChecks, LogIn } from "lucide-react";
import { qcApi } from "@/lib/api";
import type { Account } from "@/lib/types";
import { Banner, Button, Field, inputClass } from "@/components/ui";

export function LoginScreen({ onLoggedIn }: { onLoggedIn: (account: Account) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim() || !password) return;
    setSubmitting(true);
    setError(null);
    try {
      onLoggedIn(await qcApi.login(username.trim(), password));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connexion impossible");
      setPassword("");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-surface-50 px-4">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center justify-center gap-2.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-md bg-brand-600 text-white">
            <ListChecks className="h-5 w-5" />
          </div>
          <div className="leading-tight">
            <div className="font-semibold text-ink-900">Market Check</div>
            <div className="text-xs text-ink-500">Relecture des questions ouvertes</div>
          </div>
        </div>

        <form
          onSubmit={(e) => void submit(e)}
          className="space-y-4 rounded-lg border border-line bg-white p-6 shadow-sm"
        >
          <h1 className="text-base font-semibold text-ink-900">Connexion</h1>
          {error && <Banner tone="error">{error}</Banner>}
          <Field label="Identifiant">
            <input
              autoFocus
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className={inputClass}
            />
          </Field>
          <Field label="Mot de passe">
            <input
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className={inputClass}
            />
          </Field>
          <Button
            type="submit"
            variant="primary"
            className="w-full"
            loading={submitting}
            disabled={!username.trim() || !password}
            icon={<LogIn className="h-4 w-4" />}
          >
            Se connecter
          </Button>
        </form>
        <p className="mt-4 text-center text-xs text-ink-500">
          Pas de compte ? Demandez-en un à un administrateur.
        </p>
      </div>
    </div>
  );
}
