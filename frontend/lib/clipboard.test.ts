// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { copyText } from "@/lib/clipboard";

const saved: [object, string, PropertyDescriptor | undefined][] = [];

/** Replace a DOM property for one test; `afterEach` puts the original back. */
function stub(target: object, key: string, value: unknown) {
  if (!saved.some(([savedTarget, savedKey]) => savedTarget === target && savedKey === key)) {
    saved.push([target, key, Object.getOwnPropertyDescriptor(target, key)]);
  }
  Object.defineProperty(target, key, { value, configurable: true, writable: true });
}

/** execCommand stub that records what the hidden textarea held when "copy" ran. */
function execCommandStub(result: boolean | (() => boolean) = true) {
  const copied: string[] = [];
  const execCommand = vi.fn((command: string) => {
    const active = document.activeElement;
    if (command === "copy" && active instanceof HTMLTextAreaElement) copied.push(active.value);
    return typeof result === "function" ? result() : result;
  });
  stub(document, "execCommand", execCommand);
  return { execCommand, copied };
}

beforeEach(() => {
  stub(window, "isSecureContext", true);
  stub(navigator, "clipboard", undefined);
});

afterEach(() => {
  for (const [target, key, descriptor] of saved.splice(0).reverse()) {
    if (descriptor) Object.defineProperty(target, key, descriptor);
    else Reflect.deleteProperty(target, key);
  }
  document.getSelection()?.removeAllRanges();
  document.body.innerHTML = "";
});

describe("copyText", () => {
  it("uses the Clipboard API in a secure context", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    stub(navigator, "clipboard", { writeText });
    const { execCommand } = execCommandStub();

    await expect(copyText("Pasal 17 ayat (1)[1]")).resolves.toBe(true);
    expect(writeText).toHaveBeenCalledWith("Pasal 17 ayat (1)[1]");
    expect(execCommand).not.toHaveBeenCalled();
  });

  it("falls back to execCommand when the Clipboard API is missing (plain-http origin)", async () => {
    stub(window, "isSecureContext", false);
    const { execCommand, copied } = execCommandStub();

    await expect(copyText("Jawaban\n\nSumber:\n[1] UU 36 Tahun 2008")).resolves.toBe(true);
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(copied).toEqual(["Jawaban\n\nSumber:\n[1] UU 36 Tahun 2008"]);
  });

  it("falls back to execCommand when writeText rejects", async () => {
    stub(navigator, "clipboard", { writeText: vi.fn().mockRejectedValue(new DOMException("denied", "NotAllowedError")) });
    const { copied } = execCommandStub();

    await expect(copyText("abc")).resolves.toBe(true);
    expect(copied).toEqual(["abc"]);
  });

  it("reports failure when execCommand returns false or throws", async () => {
    execCommandStub(false);
    await expect(copyText("abc")).resolves.toBe(false);

    execCommandStub(() => {
      throw new Error("not allowed");
    });
    await expect(copyText("abc")).resolves.toBe(false);
    expect(document.querySelector("textarea")).toBeNull();
  });

  it("removes the textarea and restores the reader's text selection", async () => {
    document.body.innerHTML = '<p id="text">Pasal 17 ayat (1)</p>';
    const range = document.createRange();
    range.selectNodeContents(document.getElementById("text") as HTMLElement);
    document.getSelection()?.addRange(range);
    const { copied } = execCommandStub();

    await expect(copyText("abc")).resolves.toBe(true);
    expect(copied).toEqual(["abc"]);
    expect(document.querySelector("textarea")).toBeNull();
    expect(document.getSelection()?.toString()).toBe("Pasal 17 ayat (1)");
  });

  it("returns focus to the element that started the copy", async () => {
    // Separate from the selection test: jsdom collapses the selection on focus(), browsers do not.
    document.body.innerHTML = '<button id="copy" type="button">Copy</button>';
    const button = document.getElementById("copy") as HTMLButtonElement;
    button.focus();
    execCommandStub();

    await expect(copyText("abc")).resolves.toBe(true);
    expect(document.activeElement).toBe(button);
  });

  it("mounts the textarea inside an open dialog so its focus trap keeps focus", async () => {
    document.body.innerHTML = '<div role="dialog" id="dialog"><button id="copy" type="button">Copy</button></div>';
    (document.getElementById("copy") as HTMLButtonElement).focus();
    let host: Element | null = null;
    stub(
      document,
      "execCommand",
      vi.fn(() => {
        host = document.activeElement?.parentElement ?? null;
        return true;
      }),
    );

    await expect(copyText("abc")).resolves.toBe(true);
    expect(host).toBe(document.getElementById("dialog"));
  });
});
