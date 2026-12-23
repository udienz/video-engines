import type { View } from "./useView";

export const ariaSort = (view: View, sort: string) =>
  view.sort === sort ? (view.order === "asc" ? "ascending" : "descending") : undefined;
