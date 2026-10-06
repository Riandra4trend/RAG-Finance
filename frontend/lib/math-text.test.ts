import { describe, expect, it } from "vitest";

import { latexToText, normalizeMath } from "@/lib/math-text";

describe("latexToText", () => {
  it("turns commands into symbols and plain or bold text", () => {
    expect(latexToText("5% \\times \\text{Rp60.000.000,00} = \\text{Rp3.000.000,00}")).toBe(
      "5% × Rp60.000.000,00 = Rp3.000.000,00",
    );
    expect(latexToText("\\text{Rp3.000.000} + \\text{Rp21.000.000} = \\mathbf{Rp24.000.000}")).toBe(
      "Rp3.000.000 + Rp21.000.000 = **Rp24.000.000**",
    );
    expect(latexToText("\\frac{\\text{Rp2.400.000.000}}{12} \\approx \\mathbf{\\text{Rp200.000.000}}")).toBe(
      "Rp2.400.000.000 / 12 ≈ **Rp200.000.000**",
    );
    expect(latexToText("22\\% \\cdot \\left( 1 - 0{,}5 \\right)")).toBe("22% · ( 1 - 0,5 )");
  });
});

describe("normalizeMath", () => {
  it("rewrites the inline and display math of a real answer", () => {
    const answer = [
      "Lapisan 1 (5%):",
      "$5% \\times \\text{Rp60.000.000,00} = \\text{Rp3.000.000,00}$ [2]",
      "Total:",
      "$$\\text{Rp3.000.000,00} + \\text{Rp21.000.000,00} = \\mathbf{Rp24.000.000,00}$$",
    ].join("\n");
    expect(normalizeMath(answer)).toBe(
      [
        "Lapisan 1 (5%):",
        "5% × Rp60.000.000,00 = Rp3.000.000,00 [2]",
        "Total:",
        "Rp3.000.000,00 + Rp21.000.000,00 = **Rp24.000.000,00**",
      ].join("\n"),
    );
    expect(normalizeMath("Hasil \\(5\\% \\times 100\\) dan \\[\\frac{1}{2}\\]")).toBe("Hasil 5% × 100 dan 1 / 2");
  });

  it("leaves dollar amounts, plain text and code untouched", () => {
    const text = "Nilai US$100 dan US$200 [1]. Tarif 22% atas PKP.";
    expect(normalizeMath(text)).toBe(text);
    const code = "Lihat `$x \\times y$` dan\n```\n$a \\times b$\n```\nlalu $5 \\times 2$";
    expect(normalizeMath(code)).toBe("Lihat `$x \\times y$` dan\n```\n$a \\times b$\n```\nlalu 5 × 2");
  });
});
