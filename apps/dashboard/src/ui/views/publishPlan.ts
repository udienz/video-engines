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

/** The owner's choices for one TikTok target. Empty values require an explicit decision. */
export type TikTokChoice = {
  mode: "" | "public" | "draft";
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
    mode: "",
    brand_organic: false,
    branded_content: false,
    ai_generated: "",
    allow_comment: true,
    allow_duet: true,
    allow_stitch: true,
  };
}

/** What the API takes for one TikTok target, without the preview version. */
export function tiktokPlanBody(choice: TikTokChoice) {
  return {
    mode: choice.mode || null,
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
