import { Icon } from "./icons";
import { applyTheme, useTheme } from "./theme";

/** The quick switch beside the account menu. "Otomatis" is chosen on the settings page. */
export function ThemeToggle() {
  const { light } = useTheme();
  return (
    <button
      type="button"
      className="icon-button round"
      aria-label={light ? "Pakai tema malam" : "Pakai tema siang"}
      onClick={() => applyTheme(light ? "dark" : "light")}
    >
      <Icon name={light ? "moon" : "sun"} size={20} />
    </button>
  );
}
