import { Button } from "@/components/ui/button";
import { translate } from "./i18n";
import { Icon } from "./icons";
import { applyTheme, useTheme } from "./theme";

/** The quick switch in the top bar. "Otomatis" is chosen on the settings page. */
export function ThemeToggle() {
  const { light } = useTheme();
  return (
    <Button
      variant="outline"
      size="icon"
      className="rounded-full bg-card"
      aria-label={light ? translate("Pakai tema malam") : translate("Pakai tema siang")}
      onClick={() => applyTheme(light ? "dark" : "light")}
    >
      <Icon name={light ? "moon" : "sun"} size={20} />
    </Button>
  );
}
