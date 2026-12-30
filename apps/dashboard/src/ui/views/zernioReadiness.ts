/** One reading of a TikTok destination, shared by its card, its badge and the Zernio section. */
import { translate } from "../i18n";
import type { ZernioCheck } from "./zernioApi";

export type TikTokReadiness = { ready: boolean; label: string; reason?: string };

const PROBLEMS: Record<string, () => string> = {
  "zernio.posting_limit_reached": () => translate("Kuota posting TikTok akun ini sedang habis."),
  "zernio.account_restricted": () => translate("TikTok sedang membatasi akun ini."),
  "zernio.account_inactive": () => translate("Akun ini tidak aktif di Zernio."),
  "zernio.public_mode_unavailable": () => translate("Akun ini tidak mendukung posting publik."),
  "zernio.payment_required": () => translate("Zernio meminta pembayaran; periksa billing di dashboard Zernio."),
  "zernio.account_disconnected": () => translate("Akun TikTok terputus; sambungkan ulang."),
  "zernio.account_not_found": () => translate("Akun TikTok yang dipilih tidak ada lagi di Zernio."),
  "zernio.profile_not_found": () => translate("Profil Zernio yang dipilih tidak ada lagi."),
};

export function problemText(code: string): string {
  return PROBLEMS[code]?.() ?? translate("Zernio melaporkan kendala: {code}.", { code });
}

/**
 * Ready needs all of it: an enabled destination, a stored key, a bound account, and the latest
 * check saying that the account can send. A missing or failed check is never shown as ready.
 */
export function tiktokReadiness({
  enabled,
  keyConfigured,
  bound,
  check,
  failed,
  checking = false,
}: {
  enabled: boolean;
  keyConfigured: boolean;
  bound: boolean;
  check: ZernioCheck | null;
  failed: boolean;
  checking?: boolean;
}): TikTokReadiness {
  const not = (label: string, reason?: string) => ({ ready: false, label, reason });
  if (!enabled) return not(translate("Tujuan nonaktif"));
  if (!keyConfigured) return not(translate("API key Zernio belum tersimpan"));
  if (!bound) return not(translate("Akun TikTok belum dipilih"));
  if (failed) return not(translate("Pemeriksaan gagal"));
  if (!check) return not(checking ? translate("Memeriksa koneksi…") : translate("Belum diperiksa"));
  if (!check.binding_valid || !check.connection_valid) {
    const code = check.binding_problems?.[0] ?? check.problems?.[0];
    return not(translate("Belum terhubung"), code && problemText(code));
  }
  if (!check.send_ready) {
    const code = check.problems?.[0];
    return not(translate("Belum siap publikasi"), code && problemText(code));
  }
  return { ready: true, label: translate("Siap publikasi") };
}
