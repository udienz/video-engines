import { Button } from "@/components/ui/button";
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
      aria-label={light ? "Pakai tema malam" : "Pakai tema siang"}
      onClick={() => applyTheme(light ? "dark" : "light")}
    >
      <Icon name={light ? "moon" : "sun"} size={20} />
    </Button>
  );
}
