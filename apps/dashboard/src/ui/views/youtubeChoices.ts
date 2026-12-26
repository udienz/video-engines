/** YouTube video categories this platform's videos fit. */
export const CATEGORIES = [
  ["27", "Pendidikan"],
  ["28", "Sains & teknologi"],
  ["24", "Hiburan"],
  ["1", "Film & animasi"],
  ["22", "Orang & blog"],
] as const;

/** A playlist ID, also when the owner pastes the playlist's address. */
export const playlistId = (value: string) => (/[?&]list=([^&#]+)/.exec(value)?.[1] ?? value).trim();

/** The length of the tags as YouTube counts it: commas, and quotes around a tag with a space. */
export const tagLength = (tags: string[]) =>
  tags.reduce((sum, tag) => sum + tag.length + (tag.includes(" ") ? 2 : 0), Math.max(tags.length - 1, 0));
export const MAX_TAG_CHARS = 500;
