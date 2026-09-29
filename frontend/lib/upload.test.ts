import { describe, expect, it } from "vitest";

import { buildUploadForm, validateUploadFile } from "@/lib/upload";

const CONFIG = { max_upload_mb: 1, allowed_upload_extensions: ["pdf", "docx", "txt", "md", "html", "htm"] };

function file(name: string, size: number): File {
  return new File([new Uint8Array(size)], name);
}

describe("validateUploadFile", () => {
  it("accepts an allowed extension in any case", () => {
    expect(validateUploadFile(file("PMK 168 Tahun 2023.PDF", 2_048), CONFIG)).toBeNull();
  });

  it("rejects extensions outside the configured list", () => {
    expect(validateUploadFile(file("setup.exe", 2_048), CONFIG)).toMatch(/"\.exe" are not accepted/);
    expect(validateUploadFile(file("README", 2_048), CONFIG)).toMatch(/without an extension/);
  });

  it("rejects files above the size limit and empty files", () => {
    expect(validateUploadFile(file("big.pdf", 1024 * 1024 + 1), CONFIG)).toMatch(/above the 1 MB limit/);
    expect(validateUploadFile(file("exact.pdf", 1024 * 1024), CONFIG)).toBeNull();
    expect(validateUploadFile(file("empty.pdf", 0), CONFIG)).toBe("The file is empty.");
  });
});

describe("buildUploadForm", () => {
  it("omits empty optional fields and always sends the flag and status", () => {
    const form = buildUploadForm({
      file: file("uu-pph.pdf", 10),
      domain: "tax",
      title: "   ",
      document_number: " UU 36 Tahun 2008 ",
      effective_date: "",
      is_official_copy: false,
      status: "unknown",
    });
    expect(form.has("title")).toBe(false);
    expect(form.has("effective_date")).toBe(false);
    expect(form.has("official_url")).toBe(false);
    expect(form.get("document_number")).toBe("UU 36 Tahun 2008");
    expect(form.get("domain")).toBe("tax");
    expect(form.get("is_official_copy")).toBe("false");
    expect(form.get("status")).toBe("unknown");
    expect((form.get("file") as File).name).toBe("uu-pph.pdf");
  });

  it("sends a filled effective date and official copy flag", () => {
    const form = buildUploadForm({
      file: file("pmk.pdf", 10),
      domain: "tax",
      effective_date: "2024-01-01",
      official_url: "https://peraturan.go.id/pmk",
      is_official_copy: true,
      status: "active",
    });
    expect(form.get("effective_date")).toBe("2024-01-01");
    expect(form.get("official_url")).toBe("https://peraturan.go.id/pmk");
    expect(form.get("is_official_copy")).toBe("true");
  });
});
