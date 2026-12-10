"use client";

import { useCallback, useEffect, useState } from "react";
import { KeyRound, Plus, UserPlus, Users } from "lucide-react";
import { qcApi } from "@/lib/api";
import type { AppUser } from "@/lib/types";
import {
  Badge,
  Banner,
  Button,
  Card,
  EmptyState,
  Field,
  PageHeader,
  formatDate,
  inputClass,
} from "@/components/ui";
import { Modal } from "@/components/Modal";

export function UsersView({ currentUsername }: { currentUsername: string }) {
  const [users, setUsers] = useState<AppUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [resetFor, setResetFor] = useState<AppUser | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setUsers(await qcApi.listUsers());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Chargement impossible");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const update = async (user: AppUser, payload: Parameters<typeof qcApi.updateUser>[1], msg: string) => {
    setError(null);
    setNotice(null);
    try {
      const updated = await qcApi.updateUser(user.user_id, payload);
      setUsers((prev) => prev.map((u) => (u.user_id === updated.user_id ? updated : u)));
      setNotice(msg);
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Modification impossible");
      return false;
    }
  };

  return (
    <div>
      <PageHeader
        title="Utilisateurs"
        description="Comptes autorisés à se connecter. Les relecteurs ne voient que leurs lots et les lots libres."
        actions={
          <Button variant="primary" size="sm" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setCreating(true)}>
            Nouvel utilisateur
          </Button>
        }
      />

      <div className="space-y-4">
        {error && (
          <Banner tone="error" onClose={() => setError(null)}>
            {error}
          </Banner>
        )}
        {notice && (
          <Banner tone="success" onClose={() => setNotice(null)}>
            {notice}
          </Banner>
        )}

        <Card>
          {loading ? (
            <p className="p-8 text-center text-sm text-ink-500">Chargement…</p>
          ) : users.length === 0 ? (
            <EmptyState icon={<Users className="h-5 w-5" />} title="Aucun utilisateur" />
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] text-left text-sm">
                <thead>
                  <tr className="border-b border-line bg-surface-50 text-xs text-ink-500">
                    <th className="px-4 py-2.5 font-medium">Utilisateur</th>
                    <th className="px-4 py-2.5 font-medium">Rôle</th>
                    <th className="px-4 py-2.5 font-medium">Statut</th>
                    <th className="px-4 py-2.5 font-medium">Dernière connexion</th>
                    <th className="px-4 py-2.5" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {users.map((u) => {
                    const isSelf = u.username === currentUsername;
                    return (
                      <tr key={u.user_id} className={u.is_active ? "" : "text-ink-400"}>
                        <td className="px-4 py-3">
                          <div className="font-medium text-ink-900">
                            {u.display_name || u.username}
                            {isSelf && <span className="ml-1.5 text-xs font-normal text-ink-500">(vous)</span>}
                          </div>
                          <div className="text-xs text-ink-500">{u.username}</div>
                        </td>
                        <td className="px-4 py-3">
                          <select
                            aria-label={`Rôle de ${u.username}`}
                            value={u.role}
                            onChange={(e) =>
                              void update(u, { role: e.target.value }, `Rôle de ${u.username} modifié.`)
                            }
                            className={`${inputClass} h-8 w-auto text-xs`}
                          >
                            <option value="reviewer">Relecteur</option>
                            <option value="admin">Administrateur</option>
                          </select>
                        </td>
                        <td className="px-4 py-3">
                          {u.is_active ? <Badge tone="success">Actif</Badge> : <Badge>Désactivé</Badge>}
                        </td>
                        <td className="px-4 py-3 text-xs text-ink-500">
                          {u.last_login_at ? formatDate(u.last_login_at) : "Jamais"}
                        </td>
                        <td className="px-4 py-3">
                          <div className="flex justify-end gap-1.5">
                            <Button
                              size="sm"
                              variant="ghost"
                              icon={<KeyRound className="h-3.5 w-3.5" />}
                              onClick={() => setResetFor(u)}
                            >
                              Mot de passe
                            </Button>
                            {!isSelf && (
                              <Button
                                size="sm"
                                variant={u.is_active ? "danger" : "secondary"}
                                onClick={() =>
                                  void update(
                                    u,
                                    { is_active: !u.is_active },
                                    u.is_active
                                      ? `${u.username} est désactivé et déconnecté.`
                                      : `${u.username} est réactivé.`
                                  )
                                }
                              >
                                {u.is_active ? "Désactiver" : "Réactiver"}
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      {creating && (
        <CreateUserModal
          onClose={() => setCreating(false)}
          onCreated={(u) => {
            setUsers((prev) => [...prev, u].sort((a, b) => a.username.localeCompare(b.username)));
            setCreating(false);
            setNotice(`Compte « ${u.username} » créé.`);
          }}
        />
      )}
      {resetFor && (
        <PasswordModal
          title={`Nouveau mot de passe pour ${resetFor.username}`}
          onClose={() => setResetFor(null)}
          onSubmit={async (pwd) => {
            const ok = await update(
              resetFor,
              { new_password: pwd },
              `Mot de passe de ${resetFor.username} modifié.`
            );
            if (ok) setResetFor(null);
          }}
        />
      )}
    </div>
  );
}

function CreateUserModal({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (u: AppUser) => void;
}) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("reviewer");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setSaving(true);
    setError(null);
    try {
      onCreated(await qcApi.createUser({ username, password, role, display_name: displayName }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Création impossible");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title="Nouvel utilisateur"
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Annuler
          </Button>
          <Button
            variant="primary"
            loading={saving}
            disabled={!username.trim() || password.length < 8}
            icon={<UserPlus className="h-4 w-4" />}
            onClick={() => void submit()}
          >
            Créer le compte
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {error && <Banner tone="error">{error}</Banner>}
        <Field label="Identifiant" hint="Sans espace ; utilisé pour se connecter.">
          <input autoFocus value={username} onChange={(e) => setUsername(e.target.value)} className={inputClass} />
        </Field>
        <Field label="Nom affiché (facultatif)">
          <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} className={inputClass} />
        </Field>
        <Field label="Mot de passe provisoire" hint="8 caractères minimum ; l'utilisateur pourra le changer.">
          <input
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className={inputClass}
          />
        </Field>
        <Field label="Rôle">
          <select value={role} onChange={(e) => setRole(e.target.value)} className={inputClass}>
            <option value="reviewer">Relecteur : ses lots et les lots libres</option>
            <option value="admin">Administrateur : tous les lots, comptes et instructions IA</option>
          </select>
        </Field>
      </div>
    </Modal>
  );
}

export function PasswordModal({
  title,
  askCurrent = false,
  onClose,
  onSubmit,
}: {
  title: string;
  askCurrent?: boolean;
  onClose: () => void;
  onSubmit: (newPassword: string, currentPassword: string) => Promise<void>;
}) {
  const [current, setCurrent] = useState("");
  const [pwd, setPwd] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const mismatch = confirm.length > 0 && pwd !== confirm;
  const valid = pwd.length >= 8 && pwd === confirm && (!askCurrent || current.length > 0);

  return (
    <Modal
      size="sm"
      title={title}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Annuler
          </Button>
          <Button
            variant="primary"
            loading={saving}
            disabled={!valid}
            onClick={async () => {
              setSaving(true);
              try {
                await onSubmit(pwd, current);
              } finally {
                setSaving(false);
              }
            }}
          >
            Enregistrer
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        {askCurrent && (
          <Field label="Mot de passe actuel">
            <input
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(e) => setCurrent(e.target.value)}
              className={inputClass}
            />
          </Field>
        )}
        <Field label="Nouveau mot de passe" hint="8 caractères minimum.">
          <input
            autoFocus={!askCurrent}
            type="password"
            autoComplete="new-password"
            value={pwd}
            onChange={(e) => setPwd(e.target.value)}
            className={inputClass}
          />
        </Field>
        <Field label="Confirmation" hint={mismatch ? "Les deux mots de passe sont différents." : undefined}>
          <input
            type="password"
            autoComplete="new-password"
            value={confirm}
            onChange={(e) => setConfirm(e.target.value)}
            className={inputClass}
          />
        </Field>
      </div>
    </Modal>
  );
}
