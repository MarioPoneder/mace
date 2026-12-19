import { useEffect, useRef } from "react";

const FOCUSABLE =
  "button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href],summary,[tabindex]:not([tabindex='-1'])";

// True while any modal dialog is open, so page-wide shortcuts can stand aside.
export function dialogOpen(): boolean {
  return !!document.querySelector('[aria-modal="true"]');
}

// A modal dialog's keyboard behaviour: focus moves into it when it opens, Tab stays
// inside, Escape asks to close, and focus returns where it was when it closes.
// Attach the returned ref to the element with role="dialog" and aria-modal="true".
// `onClose` decides for itself whether closing is allowed (busy, unsaved edits).
export function useDialog<T extends HTMLElement = HTMLElement>(
  onClose: () => void,
) {
  const ref = useRef<T>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const elements = () =>
      Array.from(ref.current?.querySelectorAll<HTMLElement>(FOCUSABLE) || []);
    // An autoFocus field inside the dialog keeps its focus.
    if (!ref.current?.contains(document.activeElement)) elements()[0]?.focus();
    const handler = (event: KeyboardEvent) => {
      // Only the topmost dialog answers.
      const open = document.querySelectorAll('[aria-modal="true"]');
      if (open[open.length - 1] !== ref.current) return;
      if (event.key === "Escape") {
        // A list or field inside that handled Escape itself keeps it.
        if (event.defaultPrevented) return;
        event.preventDefault();
        close.current();
        return;
      }
      if (event.key !== "Tab") return;
      const list = elements();
      const first = list[0];
      const last = list[list.length - 1];
      if (!ref.current?.contains(document.activeElement)) {
        event.preventDefault();
        first?.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    document.addEventListener("keydown", handler);
    return () => {
      document.removeEventListener("keydown", handler);
      if (previous?.isConnected) previous.focus();
    };
  }, []);
  return ref;
}
