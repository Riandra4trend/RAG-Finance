/**
 * Copy plain text to the clipboard. The async Clipboard API exists only in secure contexts
 * (https, http://localhost); on plain-http LAN or server URLs `navigator.clipboard` is
 * undefined, so fall back to a hidden textarea + `document.execCommand("copy")`, which still
 * works inside a click handler. Call it directly from the click: when the Clipboard API is
 * missing, nothing is awaited before the fallback, which keeps it inside the user activation.
 */
export async function copyText(text: string): Promise<boolean> {
  if (typeof window === "undefined") return false;
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Permission denied or the document is not focused: try the legacy path.
    }
  }
  return copyWithExecCommand(text);
}

function copyWithExecCommand(text: string): boolean {
  if (typeof document.execCommand !== "function") return false;
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  // Inside a Radix modal the focus trap would pull focus out of a textarea appended to <body>.
  const host = active?.closest<HTMLElement>('[role="dialog"]') ?? document.body;
  const selection = document.getSelection();
  const saved = selection
    ? Array.from({ length: selection.rangeCount }, (_, index) => selection.getRangeAt(index).cloneRange())
    : [];

  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.setAttribute("aria-hidden", "true");
  textarea.tabIndex = -1;
  textarea.style.cssText =
    "position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;opacity:0;pointer-events:none;";
  host.appendChild(textarea);
  textarea.focus({ preventScroll: true });
  textarea.select();
  textarea.setSelectionRange(0, text.length);

  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  } finally {
    textarea.remove();
    // Leave the reader's own text selection and focus as they were.
    if (selection) {
      selection.removeAllRanges();
      for (const range of saved) selection.addRange(range);
    }
    active?.focus({ preventScroll: true });
  }
  return copied;
}
