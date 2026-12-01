import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Dashboard } from "./Dashboard";

describe("Dashboard scaffold", () => {
  it("shows a clear disconnected state without inventing production data", () => {
    render(<Dashboard />);

    expect(screen.getByRole("heading", { name: "Good morning." })).toBeTruthy();
    expect(screen.getByText("API connection is not configured")).toBeTruthy();
    expect(screen.getAllByText("—")).toHaveLength(4);
    expect(screen.getByText("No activity to show yet")).toBeTruthy();
  });
});
