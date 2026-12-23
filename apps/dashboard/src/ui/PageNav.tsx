import { Button } from "@/components/ui/button";
import { pageNumbers } from "./format";
import { translate } from "./i18n";
import { Icon } from "./icons";

export function PageNav({ page, pages, onChange }: { page: number; pages: number; onChange: (page: number) => void }) {
  if (pages <= 1) return null;
  return (
    <nav className="pages" aria-label={translate("Halaman")}>
      <Button variant="outline" type="button" disabled={page <= 1} onClick={() => onChange(page - 1)}>
        <Icon name="collapse" size={16} />
        <span className="visually-hidden">{translate("Halaman sebelumnya")}</span>
      </Button>
      {pageNumbers(page, pages).map((n, i) =>
        n === "gap" ? (
          <span key={`gap-${i}`} aria-hidden="true">
            …
          </span>
        ) : (
          <Button
            key={n}
            variant={n === page ? "default" : "outline"}
            type="button"
            aria-current={n === page ? "page" : undefined}
            aria-label={translate("Halaman {number}", { number: n })}
            onClick={() => onChange(n)}
          >
            {n}
          </Button>
        ),
      )}
      <Button variant="outline" type="button" disabled={page >= pages} onClick={() => onChange(page + 1)}>
        <Icon name="expand" size={16} />
        <span className="visually-hidden">{translate("Halaman berikutnya")}</span>
      </Button>
    </nav>
  );
}
