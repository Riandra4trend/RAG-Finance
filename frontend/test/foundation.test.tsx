import { useQuery } from "@tanstack/react-query";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { describe, expect, it } from "vitest";

import { Checkbox } from "@/components/ui/checkbox";
import { MetaList } from "@/components/ui/meta-list";
import { Progress } from "@/components/ui/progress";
import { elapsedMs, formatDuration, formatScore, NOT_SET } from "@/lib/format";
import { navigation, setMockLocation } from "@/test/navigation";
import { renderWithProviders } from "@/test/render";

function LocationProbe() {
  const pathname = usePathname();
  const params = useSearchParams();
  const router = useRouter();
  return (
    <button type="button" onClick={() => router.push("/search?q=pajak")}>
      {pathname} {params.get("domain")}
    </button>
  );
}

function QueryProbe() {
  const query = useQuery({ queryKey: ["probe"], queryFn: async () => "loaded" });
  return <p>{query.data ?? "loading"}</p>;
}

describe("test setup", () => {
  it("mocks next/navigation globally", async () => {
    setMockLocation("/resources", "domain=tax");
    renderWithProviders(<LocationProbe />);
    const button = screen.getByRole("button", { name: "/resources tax" });
    await userEvent.click(button);
    expect(navigation.router.push).toHaveBeenCalledWith("/search?q=pajak");

    setMockLocation("/");
    expect(navigation.router.push).not.toHaveBeenCalled();
  });

  it("provides a React Query client", async () => {
    const { client } = renderWithProviders(<QueryProbe />);
    expect(await screen.findByText("loaded")).toBeInTheDocument();
    expect(client.getQueryData(["probe"])).toBe("loaded");
  });
});

describe("Checkbox", () => {
  it("labels the input and links its description", async () => {
    renderWithProviders(<Checkbox label="Full scan" description="Crawl every listing page" />);
    const box = screen.getByRole("checkbox", { name: "Full scan" });
    expect(box).toHaveAccessibleDescription("Crawl every listing page");
    await userEvent.click(screen.getByText("Full scan"));
    expect(box).toBeChecked();
  });
});

describe("Progress", () => {
  it("reports its value", () => {
    renderWithProviders(<Progress value={30} max={120} label="Documents processed" />);
    const bar = screen.getByRole("progressbar", { name: "Documents processed" });
    expect(bar).toHaveAttribute("aria-valuenow", "30");
    expect(bar).toHaveAttribute("aria-valuemax", "120");
  });

  it("is indeterminate without a value", () => {
    renderWithProviders(<Progress value={null} label="Embedding" />);
    expect(screen.getByRole("progressbar", { name: "Embedding" })).not.toHaveAttribute("aria-valuenow");
  });
});

describe("MetaList", () => {
  it("skips empty values", () => {
    renderWithProviders(
      <MetaList
        items={[
          { label: "Issuer", value: "Bank Indonesia" },
          { label: "Number", value: null },
          { label: "Subject", value: "" },
          { label: "Chunks", value: 0 },
        ]}
      />,
    );
    expect(screen.getByText("Issuer")).toBeInTheDocument();
    expect(screen.getByText("Chunks")).toBeInTheDocument();
    expect(screen.queryByText("Number")).not.toBeInTheDocument();
    expect(screen.queryByText("Subject")).not.toBeInTheDocument();
  });
});

describe("format helpers", () => {
  it("formats scores", () => {
    expect(formatScore(0.123456)).toBe("0.123");
    expect(formatScore(0.5, 2)).toBe("0.50");
    expect(formatScore(null)).toBe(NOT_SET);
  });

  it("formats durations", () => {
    expect(formatDuration(12_400)).toBe("12 s");
    expect(formatDuration(185_000)).toBe("3 min 05 s");
    expect(formatDuration(3_720_000)).toBe("1 h 02 min");
    expect(formatDuration(undefined)).toBe(NOT_SET);
  });

  it("measures elapsed time against the given clock", () => {
    const start = "2026-01-01T00:00:00Z";
    const now = Date.parse("2026-01-01T00:01:00Z");
    expect(elapsedMs(start, "2026-01-01T00:00:10Z", now)).toBe(10_000);
    expect(elapsedMs(start, null, now)).toBe(60_000);
    expect(elapsedMs(null, null, now)).toBeNull();
  });
});
