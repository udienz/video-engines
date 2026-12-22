import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { NativeSelect, NativeSelectOption } from "@/components/ui/native-select";

afterEach(cleanup);

const many = Array.from({ length: 1000 }, (_, i) => `model-${i}`);

function show(onChange = vi.fn(), disabled = false) {
  render(
    <form aria-label="form">
      <label htmlFor="m">Model</label>
      <NativeSelect id="m" name="model" defaultValue="model-3" disabled={disabled} onChange={onChange}>
        {many.map((value) => (
          <NativeSelectOption key={value} value={value}>
            {value === "model-999" ? "Last one" : value}
          </NativeSelectOption>
        ))}
      </NativeSelect>
    </form>,
  );
  return screen.getByRole("combobox", { name: "Model" }) as HTMLSelectElement;
}

const search = () => screen.getByRole("combobox", { name: /Search options/ });

describe("searchable select", () => {
  it("lists every option, finds by label or value, and chooses by keyboard", () => {
    const onChange = vi.fn();
    const select = show(onChange);
    fireEvent.keyDown(select, { key: "ArrowDown" });
    expect(screen.getAllByRole("option", { hidden: false }).length).toBeGreaterThanOrEqual(1000);
    fireEvent.change(search(), { target: { value: "last" } });
    fireEvent.keyDown(search(), { key: "Enter" });
    expect(select.value).toBe("model-999");
    expect(new FormData(screen.getByRole("form") as HTMLFormElement).get("model")).toBe("model-999");
    expect(onChange).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("opens with the typed letter, says when nothing matches, and stays closed when disabled", () => {
    fireEvent.keyDown(show(), { key: "z" });
    expect((search() as HTMLInputElement).value).toBe("z");
    expect(screen.getByRole("status").textContent).toBe("No matching option.");
    cleanup();
    fireEvent.keyDown(show(vi.fn(), true), { key: "Enter" });
    expect(screen.queryByRole("listbox")).toBeNull();
  });
});
