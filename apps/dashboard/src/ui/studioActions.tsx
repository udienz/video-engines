import { useState } from "react";
import { Button } from "@/components/ui/button";
import { translate } from "./i18n";

/** A destructive action asks once, in place, and says what it will do. */
export function Confirm({
  label,
  question,
  confirmLabel,
  disabled,
  onConfirm,
}: {
  label: string;
  question: string;
  confirmLabel: string;
  disabled: boolean;
  onConfirm: () => void;
}) {
  const [asking, setAsking] = useState(false);
  if (!asking) {
    return (
      <Button variant="outline" type="button" disabled={disabled} onClick={() => setAsking(true)}>
        {label}
      </Button>
    );
  }
  return (
    <span role="group" aria-label={question} className="actions">
      <span>{question}</span>
      <Button
        type="button"
        variant="destructive"
        disabled={disabled}
        onClick={() => {
          setAsking(false);
          onConfirm();
        }}
      >
        {confirmLabel}
      </Button>
      <Button type="button" variant="outline" onClick={() => setAsking(false)}>
        {translate("Batal")}
      </Button>
    </span>
  );
}
