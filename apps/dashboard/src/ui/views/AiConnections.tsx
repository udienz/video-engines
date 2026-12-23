import { useCallback, useState, type ReactNode } from "react";
import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useResource, type Resource } from "../hooks";
import { useT } from "../i18n";
import { Loaded } from "../parts";
import type { Draft } from "../unsaved";
import { ChatRoutes } from "./ChatRoutes";
import { ImageConnection, type ImageDrafts } from "./ImageConnection";
import { SectionCard } from "./SectionCard";

/** The API refuses this account, which is a role and not a fault: say so instead of an error. */
export const ownerOnly = (error: Error | undefined) =>
  error instanceof ApiError && error.code === "auth.forbidden";

/** What a connection is for. In the body of the card: the note in its header is hidden on phones. */
function UsedFor({ children }: { children: ReactNode }) {
  const t = useT();
  return (
    <p className="muted mt-0 mb-3">
      <strong className="text-foreground">{t("Dipakai untuk:")}</strong> {children}
    </p>
  );
}

/** Every AI the production uses: what it is for, and its address, key and model together. */
export function AiConnections({
  chat,
  chatDraft,
  onChatDraft,
  imageDrafts,
  onImageDraft,
}: {
  chat: Resource<Schemas["ChatSettings"]>;
  chatDraft: Draft<Schemas["RouteInput"][]> | undefined;
  onChatDraft: (draft: Draft<Schemas["RouteInput"][]> | undefined) => void;
  imageDrafts: ImageDrafts;
  onImageDraft: (source: keyof ImageDrafts, draft: ImageDrafts[keyof ImageDrafts]) => void;
}) {
  const t = useT();
  const images = useResource(
    useCallback(() => unwrap(api.GET("/v1/owner/image-routes")), []),
    false,
  );
  // Open when a fallback is stored, and it stays as it is when that fallback is deleted.
  const [fallbackOpen, setFallbackOpen] = useState<boolean>();
  if (ownerOnly(chat.error) || ownerOnly(images.error)) {
    return (
      <SectionCard icon="lock" title={t("Koneksi AI")}>
        <p className="muted m-0">{t("Hanya pemilik yang bisa melihat dan mengubah koneksi AI.")}</p>
      </SectionCard>
    );
  }
  const fallback = images.data?.fallback;
  return (
    <>
      <SectionCard icon="link" title={t("AI teks (chat)")}>
        <UsedFor>{t("naskah dan sesi Studio, saran topik, perbaikan skill, dan akuisisi aset.")}</UsedFor>
        <ChatRoutes settings={chat} draft={chatDraft} onDraft={onChatDraft} />
      </SectionCard>
      <SectionCard icon="frame" title={t("AI gambar")}>
        <UsedFor>{t("gambar adegan video Studio. URL harus bisa dijangkau server dan runner.")}</UsedFor>
        <Loaded resource={images} what={t("koneksi AI gambar")}>
          {(config) => (
            <>
              <ImageConnection
                source="primary"
                config={config}
                reload={images.reload}
                draft={imageDrafts.primary}
                onDraft={(draft) => onImageDraft("primary", draft)}
              />
              <details
                className="mt-4 border-t pt-3"
                open={fallbackOpen ?? Boolean(fallback?.base_url || imageDrafts.fallback)}
                onToggle={(event) => setFallbackOpen(event.currentTarget.open)}
              >
                <summary className="min-h-11 font-bold">{t("Penyedia gambar cadangan")}</summary>
                <p className="muted">{t("Opsional. Dipanggil hanya bila penyedia utama gagal.")}</p>
                {fallback?.base_url && fallback.base_url === config.primary.base_url && (
                  <p className="text-warn font-bold" role="status">
                    {t("URL sama dengan penyedia utama: kalau router itu mati, cadangan ikut mati.")}
                  </p>
                )}
                <ImageConnection
                  source="fallback"
                  config={config}
                  reload={images.reload}
                  draft={imageDrafts.fallback}
                  onDraft={(draft) => onImageDraft("fallback", draft)}
                />
              </details>
            </>
          )}
        </Loaded>
      </SectionCard>
    </>
  );
}
