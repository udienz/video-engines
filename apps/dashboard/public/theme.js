// Sets the theme before the first paint, so the page does not flash. index.html loads it as a plain
// script (the content security policy refuses inline scripts). Keep the rule in step with `isLight`
// in src/ui/theme.ts: a test runs both on the same cases.
try {
  var stored = localStorage.getItem("ve.theme");
  var dark = matchMedia("(prefers-color-scheme: dark)").matches;
  if (stored === "light" || (stored !== "dark" && !dark)) {
    document.documentElement.classList.add("light");
  }
} catch (e) {
  // Storage or matchMedia is missing: the dark theme stays.
}
