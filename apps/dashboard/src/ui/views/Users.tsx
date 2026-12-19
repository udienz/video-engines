import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { when } from "../format";
import { useResource } from "../hooks";
import { Icon } from "../icons";
import { translate, useT } from "../i18n";
import { Failure, Table } from "../parts";
import { SectionCard } from "./SectionCard";

type User = Schemas["UserOut"];
type Invitation = Schemas["InvitationOut"];
type Role = "owner" | "operator" | "viewer" | "test";
type Status = "active" | "disabled" | "archived";

export const ROLES: [Role, string][] = [
  ["owner", "Pemilik"],
  ["operator", "Operator"],
  ["viewer", "Pembaca"],
  ["test", "Uji sementara"],
];
const ROLE_NAME: Record<string, string> = Object.fromEntries(ROLES);
export const STATUSES: [Status, string][] = [
  ["active", "Aktif"],
  ["disabled", "Dinonaktifkan"],
  ["archived", "Diarsipkan"],
];
function roleLabel(role: string) {
  return translate(ROLE_NAME[role] ?? role);
}

function conflictText(code: string, message: string): string {
  switch (code) {
    case "user.last_owner":
      return translate("Setidaknya satu pemilik aktif harus tetap ada.");
    case "user.test_not_allowed":
      return translate("Akun uji hanya ada di PREPROD.");
    case "user.test_needs_expiry":
      return translate("Akun uji harus punya masa berlaku.");
    case "auth.recent_auth_required":
      return translate("Masuk ulang dulu sebelum mengubah hal ini.");
    case "user.transfer_target_unproven":
      return translate("Orang itu harus pernah masuk sekali sebelum menerima kepemilikan.");
    default:
      return message;
  }
}

/** Owner-managed accounts: local passwords, OIDC invitations, roles and sessions. */
export function Users() {
  const t = useT();
  const users = useResource(useCallback(() => unwrap(api.GET("/v1/owner/users")), []), false);
  const invitations = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/users/invitations")), []),
    false,
  );
  const auth = useResource(useCallback(() => unwrap(api.GET("/v1/owner/auth")), []), false);
  const environment = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/environment")), []),
    false,
  );
  const [error, setError] = useState<string | undefined>();
  const [note, setNote] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);

  function report(caught: unknown, fallback: string) {
    if (caught instanceof ApiError) setError(conflictText(caught.code, caught.message));
    else setError(fallback);
  }

  async function act(run: () => Promise<unknown>, done: string, fallback: string) {
    setBusy(true);
    setError(undefined);
    setNote(undefined);
    try {
      await run();
      users.reload();
      invitations.reload();
      setNote(done);
    } catch (caught) {
      report(caught, fallback);
    } finally {
      setBusy(false);
    }
  }

  const oidcOn = auth.data?.oidc_enabled ?? false;
  const passwordOn = auth.data?.password_enabled ?? false;
  const preprod =
    environment.data !== undefined &&
    !environment.data.production &&
    environment.data.environment === "preprod";

  return (
    <>
      {error && (
        <p className="failure m-0" role="alert">
          {error}
        </p>
      )}
      {note && (
        <p className="text-good m-0 font-bold" role="status">
          {note}
        </p>
      )}

      <SectionCard
        icon="user"
        title={t("Daftar pengguna")}
        note={t("Berlaku hanya di deployment ini. Akun di deployment lain diatur terpisah.")}
      >
        {users.error ? (
          <Failure error={users.error} />
        ) : (
          <Table
            caption={t("Daftar pengguna")}
            columns={[
              t("Nama"),
              t("Login"),
              t("Jenis"),
              t("Peran"),
              t("Status"),
              t("Masuk terakhir"),
              t("Tindakan"),
            ]}
            empty={t("Belum ada pengguna.")}
            rows={(users.data ?? []).map((user) => ({ key: user.subject, cells: userCells(user) }))}
          />
        )}
      </SectionCard>

      <SectionCard
        icon="key"
        title={t("Tambah akun password")}
        note={
          passwordOn
            ? t("Akun lokal masuk dengan nama pengguna dan passphrase.")
            : t("Aktifkan dulu masuk dengan password di tab Keamanan.")
        }
      >
        <PasswordUserForm
          disabled={busy || !passwordOn}
          onDone={(done) => void act(done, t("Akun baru dibuat."), t("Akun tidak tersimpan. Coba lagi."))}
        />
      </SectionCard>

      <SectionCard
        icon="link"
        title={t("Undangan OIDC")}
        note={
          oidcOn
            ? t("Undangan terikat ke issuer dan email terverifikasi sekaligus; sekali dipakai, habis.")
            : t("OIDC tidak dikonfigurasi di host ini.")
        }
      >
        {invitations.error ? (
          <Failure error={invitations.error} />
        ) : (
          <Table
            caption={t("Undangan OIDC")}
            columns={[t("Email"), t("Peran"), t("Kedaluwarsa"), t("Tindakan")]}
            empty={t("Tidak ada undangan yang menunggu.")}
            rows={(invitations.data ?? []).map((invitation) => ({
              key: invitation.id,
              cells: [
                invitation.email,
                roleLabel(invitation.role),
                when(invitation.expires_at),
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    void act(
                      () =>
                        unwrap(
                          api.DELETE("/v1/owner/users/invitations/{invitation_id}", {
                            params: { path: { invitation_id: invitation.id } },
                          }),
                        ),
                      t("Undangan dibatalkan."),
                      t("Undangan tidak bisa dibatalkan."),
                    )
                  }
                >
                  {t("Batalkan")}
                </Button>,
              ],
            }))}
          />
        )}
        <InvitationForm
          disabled={busy || !oidcOn}
          preprod={preprod}
          onDone={(invitation) => {
            invitations.reload();
            setError(undefined);
            setNote(
              t("Undangan dibuat untuk {email}. Akun muncul setelah orang itu masuk.", {
                email: invitation.email,
              }),
            );
          }}
        />
      </SectionCard>
    </>
  );

  function userCells(user: User) {
    return [
      <span className="block">
        <strong>{user.display_name}</strong>
        <span className="block max-w-64 break-words text-sm text-muted-foreground">{user.subject}</span>
      </span>,
      user.login ?? "–",
      user.kind === "local" ? t("Lokal") : "OIDC",
      <RoleSelect
        user={user}
        preprod={preprod}
        disabled={busy}
        onChange={(role) =>
          void act(
            () =>
              unwrap(
                api.PATCH("/v1/owner/users/{subject}", {
                  params: { path: { subject: user.subject } },
                  body: { role },
                }),
              ),
            t("Peran disimpan."),
            t("Peran tidak tersimpan."),
          )
        }
      />,
      <StatusSelect
        user={user}
        disabled={busy}
        onChange={(status) =>
          void act(
            () =>
              unwrap(
                api.PATCH("/v1/owner/users/{subject}", {
                  params: { path: { subject: user.subject } },
                  body: { status },
                }),
              ),
            t("Status disimpan."),
            t("Status tidak tersimpan."),
          )
        }
      />,
      user.expires_at ? t("sampai {date}", { date: when(user.expires_at) }) : when(user.last_login_at),
      <span className="flex flex-wrap gap-2">
        {user.kind === "local" && (
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => {
              const password = window.prompt(t("Passphrase baru untuk {name}", { name: user.display_name }));
              if (!password) return;
              void act(
                () =>
                  unwrap(
                    api.POST("/v1/owner/users/{subject}/reset-password", {
                      params: { path: { subject: user.subject } },
                      body: { password },
                    }),
                  ),
                t("Passphrase diganti; semua sesinya berakhir."),
                t("Passphrase tidak tersimpan."),
              );
            }}
          >
            {t("Ganti passphrase")}
          </Button>
        )}
        <Button
          variant="outline"
          disabled={busy}
          onClick={() =>
            void act(
              () =>
                unwrap(
                  api.POST("/v1/owner/users/{subject}/sessions/revoke", {
                    params: { path: { subject: user.subject } },
                  }),
                ),
              t("Semua sesi pengguna itu berakhir."),
              t("Sesi tidak bisa dicabut."),
            )
          }
        >
          <Icon name="logout" size={16} /> {t("Akhiri sesi")}
        </Button>
      </span>,
    ];
  }
}

function RoleSelect({
  user,
  preprod,
  disabled,
  onChange,
}: {
  user: User;
  preprod: boolean;
  disabled: boolean;
  onChange: (role: Role) => void;
}) {
  const t = useT();
  // A host that is not PREPROD does not offer the test role, but still shows an existing value.
  const offered = ROLES.filter(([value]) => preprod || value !== "test");
  const values = offered.some(([value]) => value === user.role)
    ? offered
    : [...offered, [user.role, ROLE_NAME[user.role] ?? user.role] as [string, string]];
  return (
    <NativeSelect
      aria-label={t("Peran untuk {name}", { name: user.display_name })}
      value={user.role}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value as Role)}
    >
      {values.map(([value, label]) => (
        <option key={value} value={value}>
          {translate(label)}
        </option>
      ))}
    </NativeSelect>
  );
}

function StatusSelect({
  user,
  disabled,
  onChange,
}: {
  user: User;
  disabled: boolean;
  onChange: (status: Status) => void;
}) {
  const t = useT();
  return (
    <NativeSelect
      aria-label={t("Status untuk {name}", { name: user.display_name })}
      value={user.status}
      disabled={disabled}
      onChange={(event) => onChange(event.target.value as Status)}
    >
      {STATUSES.map(([value, label]) => (
        <option key={value} value={value}>
          {translate(label)}
        </option>
      ))}
    </NativeSelect>
  );
}

function PasswordUserForm({
  disabled,
  onDone,
}: {
  disabled: boolean;
  onDone: (run: () => Promise<unknown>) => void;
}) {
  const t = useT();
  const [login, setLogin] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [expires, setExpires] = useState("");
  const valid = login.trim() && password.length > 0;
  return (
    <form
      className="stack"
      onSubmit={(event) => {
        event.preventDefault();
        if (!valid || disabled) return;
        onDone(() =>
          unwrap(
            api.POST("/v1/owner/users", {
              body: {
                kind: "local",
                role: role as Role,
                login: login.trim(),
                display_name: displayName.trim() || undefined,
                password,
                expires_at: role === "test" && expires ? new Date(expires).toISOString() : undefined,
              },
            }),
          ),
        );
        setLogin("");
        setDisplayName("");
        setPassword("");
        setExpires("");
        setRole("viewer");
      }}
    >
      <div className="fields">
        <div className="field">
          <label htmlFor="new-login">{t("Nama pengguna")}</label>
          <Input id="new-login" value={login} onChange={(e) => setLogin(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="new-name">{t("Nama tampilan")}</label>
          <Input id="new-name" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="new-role">{t("Peran")}</label>
          <NativeSelect id="new-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {ROLES.map(([value, label]) => (
              <option key={value} value={value}>
                {translate(label)}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="field">
          <label htmlFor="new-password">{t("Passphrase")}</label>
          <Input
            id="new-password"
            type="password"
            autoComplete="new-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </div>
        {role === "test" && (
          <div className="field">
            <label htmlFor="new-expires">{t("Berlaku sampai")}</label>
            <Input
              id="new-expires"
              type="datetime-local"
              value={expires}
              onChange={(e) => setExpires(e.target.value)}
              required
            />
          </div>
        )}
      </div>
      <div>
        <Button type="submit" variant="outline" disabled={disabled || !valid}>
          <Icon name="plus" size={16} /> {t("Buat akun")}
        </Button>
      </div>
    </form>
  );
}

function InvitationForm({
  disabled,
  preprod,
  onDone,
}: {
  disabled: boolean;
  preprod: boolean;
  onDone: (invitation: Invitation) => void;
}) {
  const t = useT();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | undefined>();

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (disabled || !email.trim()) return;
    setError(undefined);
    try {
      const invitation = await unwrap(
        api.POST("/v1/owner/users/invitations", {
          body: { email: email.trim(), role: role as Role },
        }),
      );
      setEmail("");
      setRole("viewer");
      onDone(invitation);
    } catch (caught) {
      setError(caught instanceof ApiError ? conflictText(caught.code, caught.message) : t("Undangan tidak terkirim."));
    }
  }

  return (
    <form className="stack" onSubmit={submit}>
      <div className="fields">
        <div className="field">
          <label htmlFor="invite-email">{t("Email yang sudah terverifikasi di OIDC")}</label>
          <Input
            id="invite-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </div>
        <div className="field">
          <label htmlFor="invite-role">{t("Peran")}</label>
          <NativeSelect id="invite-role" value={role} onChange={(e) => setRole(e.target.value as Role)}>
            {ROLES.filter(([value]) => preprod || value !== "test").map(([value, label]) => (
              <option key={value} value={value}>
                {translate(label)}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {error && (
        <p className="failure m-0" role="alert">
          {error}
        </p>
      )}
      <div>
        <Button type="submit" variant="outline" disabled={disabled || !email.trim()}>
          <Icon name="plus" size={16} /> {t("Undang")}
        </Button>
      </div>
    </form>
  );
}
