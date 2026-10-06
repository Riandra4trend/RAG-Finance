import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { DomainSelector } from "@/components/chat/domain-selector";
import { EmptyChat } from "@/components/chat/empty-chat";
import type { DomainInfo } from "@/types/api";

const DOMAINS: DomainInfo[] = [
  {
    key: "finance",
    label: "Finance / Keuangan",
    short_label: "Keuangan",
    description: "Bank Indonesia dan OJK",
    suggested_questions: ["Apa kewajiban bank terkait TI?", "Apa itu POJK?", "Laporan LPS?"],
  },
  {
    key: "tax",
    label: "Tax / Perpajakan",
    short_label: "Perpajakan",
    description: "DJP dan Kemenkeu",
    suggested_questions: ["Bayar jasa ke vendor, ada pajaknya?", "Tarif PPN 2025?"],
  },
];

describe("DomainSelector", () => {
  it('offers "Otomatis" first and selected by default in the chat', async () => {
    const onChange = vi.fn();
    render(<DomainSelector allowAuto domains={DOMAINS} value={null} onChange={onChange} />);
    const radios = screen.getAllByRole("radio");
    expect(radios.map((radio) => radio.closest("label")?.textContent)).toEqual([
      "Otomatis",
      "Finance / Keuangan",
      "Tax / Perpajakan",
    ]);
    expect(screen.getByRole("radio", { name: "Otomatis" })).toBeChecked();

    await userEvent.click(screen.getByRole("radio", { name: "Tax / Perpajakan" }));
    expect(onChange).toHaveBeenLastCalledWith("tax");
  });

  it('switches back to "Otomatis" (null)', async () => {
    const onChange = vi.fn();
    render(<DomainSelector allowAuto domains={DOMAINS} value="tax" onChange={onChange} />);
    expect(screen.getByRole("radio", { name: "Tax / Perpajakan" })).toBeChecked();
    await userEvent.click(screen.getByRole("radio", { name: "Otomatis" }));
    expect(onChange).toHaveBeenLastCalledWith(null);
  });

  it('has no "Otomatis" where a domain is always chosen', () => {
    render(<DomainSelector domains={DOMAINS} value="finance" onChange={vi.fn()} />);
    expect(screen.queryByRole("radio", { name: "Otomatis" })).toBeNull();
    expect(screen.getByRole("radio", { name: "Finance / Keuangan" })).toBeChecked();
  });
});

describe("EmptyChat suggestions", () => {
  it('mixes the domains\' suggested questions with "Otomatis"', () => {
    render(<EmptyChat domain={undefined} domains={DOMAINS} loading={false} onPick={vi.fn()} />);
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      "Apa kewajiban bank terkait TI?",
      "Bayar jasa ke vendor, ada pajaknya?",
      "Apa itu POJK?",
      "Tarif PPN 2025?",
    ]);
    expect(screen.getByRole("heading", { name: "Suggested questions" })).toBeInTheDocument();
  });

  it("shows the chosen domain's suggested questions", () => {
    render(<EmptyChat domain={DOMAINS[1]} domains={DOMAINS} loading={false} onPick={vi.fn()} />);
    expect(screen.getAllByRole("button")).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Suggested questions · Perpajakan" })).toBeInTheDocument();
  });
});
