import type { AppConfig, RegulationStatus } from "@/types/api";

/** Form fields of POST /api/documents/upload (backend/api/routes/documents.py). */
export interface UploadInput {
  file: File;
  domain: string;
  title?: string;
  document_number?: string;
  document_type?: string;
  issuer?: string;
  official_url?: string;
  is_official_copy: boolean;
  status: RegulationStatus;
  /** yyyy-mm-dd from `<input type="date">`. */
  effective_date?: string;
}

export const OFFICIAL_URL_PATTERN = /^https?:\/\/\S+$/;

export function fileExtension(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot === -1 ? "" : name.slice(dot + 1).toLowerCase();
}

/** Client-side mirror of the server checks (backend/ingestion/validation.py): empty, size, extension. */
export function validateUploadFile(
  file: File,
  config: Pick<AppConfig, "max_upload_mb" | "allowed_upload_extensions">,
): string | null {
  if (file.size === 0) return "The file is empty.";
  if (file.size > config.max_upload_mb * 1024 * 1024) {
    return `The file is ${(file.size / 1_048_576).toFixed(1)} MB, above the ${config.max_upload_mb} MB limit.`;
  }
  const extension = fileExtension(file.name);
  if (!config.allowed_upload_extensions.includes(extension)) {
    const allowed = config.allowed_upload_extensions.map((item) => `.${item}`).join(", ");
    return `${extension ? `Files with extension ".${extension}"` : "Files without an extension"} are not accepted. Upload one of: ${allowed}.`;
  }
  return null;
}

const OPTIONAL_FIELDS = ["title", "document_number", "document_type", "issuer", "official_url", "effective_date"] as const;

/**
 * Multipart body for the upload. Empty optional fields are left out: FastAPI parses
 * `effective_date` as a date and rejects "" with a 422.
 */
export function buildUploadForm(input: UploadInput): FormData {
  const form = new FormData();
  form.append("file", input.file);
  form.append("domain", input.domain);
  for (const field of OPTIONAL_FIELDS) {
    const value = input[field]?.trim();
    if (value) form.append(field, value);
  }
  form.append("is_official_copy", input.is_official_copy ? "true" : "false");
  form.append("status", input.status);
  return form;
}
