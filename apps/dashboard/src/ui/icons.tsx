const PATHS: Record<string, string> = {
  home: "M3 11 12 3l9 8M5 10v10h5v-6h4v6h5V10",
  layers: "m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5",
  graph: "M12 7a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM5 22a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm14 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM11 7l-5 10m7-10 5 10M7.5 19.5h9",
  server: "M4 4h16v7H4zM4 13h16v7H4zM8 7.5h.01M8 16.500h.01M13 7.500h3M13 16.500h3",
  folder: "M3 6h6l2 3h10v10H3z",
  shield: "M12 3 4 6v6c0 5 3.400 8 8 9 4.600-1 8-4 8-9V6l-8-3Zm-3.500 9 2.500 2.500 4.500-5",
  list: "M9 6h12M9 12h12M9 18h12M4 6h.01M4 12h.01M4 18h.01",
  gear: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM10.300 3h3.400l.5 2.600 1.700.7 2.200-1.500 2.400 2.400-1.500 2.200.7 1.700 2.600.5v3.400l-2.600.5-.7 1.700 1.500 2.200-2.400 2.400-2.200-1.500-1.700.7-.5 2.600h-3.400l-.5-2.600-1.700-.7-2.200 1.500-2.400-2.400 1.500-2.200-.7-1.700-2.600-.5v-3.400l2.600-.5.7-1.700-1.500-2.200 2.400-2.400 2.200 1.500 1.700-.7.5-2.600Z",
  clapper: "M4 10h16v10H4zM4 10l-1-4 15.500-3.500 1 4L4 10Zm4-5 3 3.500m2-4.500 3 3.500",
  doc: "M6 3h9l4 4v14H6zM9 12h7M9 16h7M9 8h3",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm0-14v5l3 2",
  check: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18Zm-4-9 3 3 5-6",
  pause: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18ZM9.500 9v6m5-6v6",
  ring: "M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16Z",
  spinner: "M12 3a9 9 0 1 0 9 9",
  user: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-8 9c0-4 3.600-6 8-6s8 2 8 6",
  warning: "M12 3 2 20h20L12 3Zm0 6v5m0 3h.01",
  lock: "M5 11h14v10H5zM8 11V7a4 4 0 0 1 8 0v4M12 15v2",
  play: "M8 5v14l11-7z",
  frame: "M4 8V4h4m8 0h4v4M4 16v4h4m12-4v4h-4",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  dots: "M12 5h.01M12 12h.01M12 19h.01",
  chevron: "m6 9 6 6 6-6",
  sun: "M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm0-13v2m0 14v2M3 12h2m14 0h2M5.6 5.6 7 7m10 10 1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4",
  moon: "M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z",
  menu: "M4 6h16M4 12h16M4 18h16",
  close: "M6 6l12 12M18 6 6 18",
  collapse: "m15 6-6 6 6 6",
  expand: "m9 6 6 6-6 6",
};

/** Decorative: whatever an icon says is also written next to it or in a label. */
export function Icon({ name, size = 20 }: { name: string; size?: number }) {
  return (
    <svg
      className={`icon icon-${name}`}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      <path d={PATHS[name] ?? PATHS.ring} />
    </svg>
  );
}
