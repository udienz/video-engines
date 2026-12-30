/** The fields the owner may edit at handoff. The words match the editorial handoff. */
export type Edits = {
  description?: string;
  tags?: string[];
  license?: "standard" | "creative_commons";
  embeddable?: boolean;
  public_stats_viewable?: boolean;
  contains_synthetic_media?: boolean;
  category_id?: string;
  playlist_id?: string;
  notify_subscribers?: boolean;
  thumbnail?: boolean;
  thumb_offset_ms?: number;
};

/** The owner's choices for one TikTok target. An empty AI label needs a decision when unknown. */
export type TikTokChoice = {
  // Zernio only posts publicly, and the approval click under that statement is the choice.
  mode: "public";
  brand_organic: boolean;
  branded_content: boolean;
  ai_generated: "" | "yes" | "no";
  allow_comment: boolean;
  allow_duet: boolean;
  allow_stitch: boolean;
  thumbnail_offset_ms?: number;
};

export function newTikTokChoice(): TikTokChoice {
  return {
    mode: "public",
    brand_organic: false,
    branded_content: false,
    ai_generated: "",
    allow_comment: false,
    allow_duet: false,
    allow_stitch: false,
  };
}

/** The label on screen: the owner's choice, else what the package metadata already says. */
export function effectiveAiLabel(
  choice: TikTokChoice,
  view: { ai_generated: boolean | null } | undefined,
): TikTokChoice["ai_generated"] {
  if (choice.ai_generated !== "" || typeof view?.ai_generated !== "boolean") {
    return choice.ai_generated;
  }
  return view.ai_generated ? "yes" : "no";
}

/** What the API takes for one TikTok target, without the preview version. */
export function tiktokPlanBody(choice: TikTokChoice) {
  return {
    mode: choice.mode,
    brand_organic: choice.brand_organic,
    branded_content: choice.branded_content,
    ai_generated:
      choice.ai_generated === "" ? null : choice.ai_generated === "yes",
    allow_comment: choice.allow_comment,
    allow_duet: choice.allow_duet,
    allow_stitch: choice.allow_stitch,
    thumbnail_offset_ms:
      choice.thumbnail_offset_ms === undefined ? null : choice.thumbnail_offset_ms,
  };
}

/** What the API takes: only what the owner changed, and the time as UTC. */
export function planOf(edits: Edits, publishAt: string) {
  const overrides = Object.fromEntries(
    Object.entries(edits).filter(([, value]) => value !== undefined),
  );
  return {
    overrides: Object.keys(overrides).length > 0 ? overrides : null,
    publish_at: publishAt ? new Date(publishAt).toISOString() : null,
  };
}

/** Z4 added provider and reason fields to TikTok targets; the generated schema lags until Z7. */
export type ZernioTarget = import("../../api/client").Schemas["Target"] & {
  provider?: string | null;
  reason_code?: string | null;
  reason?: string | null;
  consequence?: string | null;
};

export type ZernioIdentity = {
  platform?: string;
  profile_id?: string;
  profile_name?: string | null;
  timezone?: string | null;
  account_id?: string;
  username?: string | null;
  display_name?: string | null;
  connection_id?: string | null;
  connection_status?: string | null;
  account_status?: string | null;
};

export type ZernioBinding = {
  profile_id?: string;
  account_id?: string;
  connection_id?: string | null;
  credential_name?: string | null;
};

export type ZernioCapabilities = {
  supports_public?: boolean;
  max_video_duration_sec?: number | null;
  privacy_levels?: { value?: string; label?: string }[];
  interaction_settings?: Record<string, { enabled?: boolean; label?: string }>;
  [key: string]: unknown;
};

export type ZernioInteractions = {
  allow_comment?: boolean;
  allow_duet?: boolean;
  allow_stitch?: boolean;
  [key: string]: unknown;
};

export type ZernioDisclosure = {
  ai_generated?: boolean | null;
  brand_organic?: boolean | null;
  branded_content?: boolean | null;
  contains_synthetic_media?: boolean | null;
  [key: string]: unknown;
};

export type ZernioCover = { thumbnail_offset_ms?: number | null; [key: string]: unknown };

export type ZernioTargetPlanView = import("../../api/client").Schemas["TargetPlanView"] & {
  provider?: string;
  contract_version?: string | null;
  audience?: string | null;
  zernio_binding?: ZernioBinding | null;
  identity?: ZernioIdentity | null;
  capabilities?: ZernioCapabilities | null;
  interactions?: ZernioInteractions | null;
  disclosure?: ZernioDisclosure | null;
  cover?: ZernioCover | null;
};

export type ZernioPlan = Omit<
  import("../../api/client").Schemas["PublicationPlan"],
  "targets" | "target_plans"
> & {
  targets: ZernioTarget[];
  target_plans?: Record<string, ZernioTargetPlanView>;
};

/** True when no Zernio account is bound yet, so this TikTok target cannot be sent. */
export function zernioMissing(target: ZernioTarget): boolean {
  return (
    target.platform === "tiktok" &&
    (target.reason_code === "tiktok.native_disabled" || target.provider === "native")
  );
}
