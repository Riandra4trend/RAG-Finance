import type { AmendmentNote } from "@/types/api";

/** "Yes" / "No", or null (hidden in a MetaList) when the value was not recorded. */
export function yesNo(value: boolean | null | undefined): string | null {
  return value == null ? null : value ? "Yes" : "No";
}

/**
 * How an amended article's older and amended wording are linked (backend/retrieval/amendments.py). The
 * amended wording is the latest amendment the sources hold, not proof of the wording in force.
 */
export function amendmentNoteLabel(note: AmendmentNote): string {
  const refs = note.numbers.map((number) => `[${number}]`).join("");
  const latest = note.as_of ? `latest amended wording up to ${note.as_of}` : "latest amended wording";
  if (note.role === "superseded") {
    const pointer = refs ? `; ${latest} ${refs}` : "; amended wording not in the evidence";
    const asked = note.asked ? ` (the question names ${note.asked})` : "";
    return `Old wording: ${note.article} amended by ${note.amended_by}${pointer}${asked}`;
  }
  if (note.role === "amending") {
    return `Amended wording of ${note.article} ${note.regulation} (${note.amended_by})${refs ? `; replaces ${refs}` : ""}`;
  }
  return `Cites ${note.article} ${note.regulation}, amended by ${note.amended_by}${refs ? `; ${latest} ${refs}` : ""}`;
}
