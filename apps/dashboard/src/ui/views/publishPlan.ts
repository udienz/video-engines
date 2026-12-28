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
