import React, { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronsUpDown, Search } from "lucide-react";

export type Option = {
  value: string;
  label: string;
  description?: string;
  meta?: string;
  group?: string;
  leading?: React.ReactNode;
  // A count of things waiting, shown as a badge on the option.
  badge?: number;
  badgeLabel?: string;
};

export type Action = { label: string; icon?: React.ReactNode; run: () => void };

// A button that opens a list of choices, searchable when the list is long enough to need it.
// Keyboard: Enter or arrow keys open it, arrows move, Enter (or Space on the
// button) picks, Escape closes, Tab moves on and closes.
export function Combobox({
  label,
  value,
  options,
  onChange,
  placeholder = "Choose…",
  searchPlaceholder = "Find…",
  searchable = options.length > 6,
  actions = [],
  disabled = false,
  trigger,
  className = "",
  emptyText = "Nothing matches.",
  triggerExtra,
}: {
  label: string;
  value: string;
  options: Option[];
  onChange: (value: string) => void;
  placeholder?: string;
  searchPlaceholder?: string;
  searchable?: boolean;
  actions?: Action[];
  disabled?: boolean;
  // Shown on the closed button, after the value: e.g. a dot when another option waits.
  triggerExtra?: React.ReactNode;
  trigger?: React.ReactNode;
  className?: string;
  emptyText?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  const q = query.trim().toLowerCase();
  const shown = options.filter(
    (o) =>
      !q ||
      o.label.toLowerCase().includes(q) ||
      o.value.toLowerCase().includes(q) ||
      (o.description || "").toLowerCase().includes(q),
  );
  const items = [
    ...shown.map((o) => ({ kind: "option" as const, o })),
    ...actions.map((a) => ({ kind: "action" as const, a })),
  ];
  const selected = options.find((o) => o.value === value);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  useEffect(() => {
    if (open) {
      setQuery("");
      setActive(
        Math.max(
          0,
          shown.findIndex((o) => o.value === value),
        ),
      );
    }
  }, [open]);
  useEffect(() => {
    list.current
      ?.querySelector(`[data-index="${active}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  function choose(index: number) {
    const item = items[index];
    if (!item) return;
    setOpen(false);
    button.current?.focus();
    if (item.kind === "option") onChange(item.o.value);
    else item.a.run();
  }
  function keys(e: React.KeyboardEvent) {
    if (!open) {
      if (["ArrowDown", "ArrowUp"].includes(e.key)) {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      setOpen(false);
      button.current?.focus();
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((i) => Math.min(items.length - 1, i + 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === "Home" || e.key === "End") {
      if (e.target !== button.current && searchable) return;
      e.preventDefault();
      setActive(e.key === "Home" ? 0 : items.length - 1);
    } else if (
      e.key === "Enter" ||
      (e.key === " " && (!searchable || e.target === button.current))
    ) {
      // Enter (and Space on the trigger) picks the highlighted row instead of
      // toggling the list shut through the button's click.
      e.preventDefault();
      choose(active);
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  }

  let lastGroup: string | undefined;
  return (
    <div
      className={"combobox " + className}
      ref={root}
      onKeyDown={keys}
      onBlur={(e) => {
        if (open && !root.current?.contains(e.relatedTarget as Node | null))
          setOpen(false);
      }}
    >
      <button
        type="button"
        ref={button}
        className="combobox-trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={label}
        data-value={value}
        aria-controls={open ? id : undefined}
        aria-activedescendant={
          open && !searchable && items.length ? id + "-" + active : undefined
        }
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {trigger ?? (
          <span className="combobox-value">
            {selected?.leading}
            <span>{selected?.label || value || placeholder}</span>
          </span>
        )}
        {triggerExtra}
        <ChevronsUpDown size={15} strokeWidth={1.75} aria-hidden="true" />
      </button>
      {open && (
        <div
          className="combobox-panel"
          // Clicks on headings or gaps must not blur the list shut.
          onMouseDown={(e) => {
            if (!(e.target as HTMLElement).closest("input")) e.preventDefault();
          }}
        >
          {searchable && (
            <label className="combobox-search">
              <Search size={15} strokeWidth={1.75} aria-hidden="true" />
              <input
                autoFocus
                aria-label={searchPlaceholder.replace("…", "")}
                aria-controls={id}
                aria-activedescendant={id + "-" + active}
                placeholder={searchPlaceholder}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  setActive(0);
                }}
              />
            </label>
          )}
          <div role="listbox" id={id} aria-label={label} ref={list}>
            {shown.map((o, i) => {
              const heading = o.group !== lastGroup ? o.group : undefined;
              lastGroup = o.group;
              return (
                <React.Fragment key={o.value}>
                  {heading && <p className="combobox-group">{heading}</p>}
                  <div
                    role="option"
                    id={id + "-" + i}
                    data-index={i}
                    aria-selected={o.value === value}
                    className={
                      "combobox-option" +
                      (i === active ? " active" : "") +
                      (o.value === value ? " selected" : "")
                    }
                    title={o.label}
                    onMouseEnter={() => setActive(i)}
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => choose(i)}
                  >
                    {o.leading}
                    <span className="combobox-text">
                      <span>{o.label}</span>
                      {o.description && <small>{o.description}</small>}
                    </span>
                    {o.meta && <span className="combobox-meta">{o.meta}</span>}
                    {!!o.badge && (
                      <span
                        className="nav-count pending"
                        aria-label={o.badgeLabel || o.badge + " waiting"}
                      >
                        {o.badge}
                      </span>
                    )}
                    {o.value === value && (
                      <Check size={15} strokeWidth={2} aria-hidden="true" />
                    )}
                  </div>
                </React.Fragment>
              );
            })}
            {shown.length === 0 && (
              <p className="combobox-empty">{emptyText}</p>
            )}
          </div>
          {actions.length > 0 && (
            <div className="combobox-actions">
              {actions.map((a, j) => (
                <button
                  type="button"
                  key={a.label}
                  id={id + "-" + (shown.length + j)}
                  tabIndex={-1}
                  data-index={shown.length + j}
                  className={shown.length + j === active ? "active" : ""}
                  onMouseEnter={() => setActive(shown.length + j)}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => choose(shown.length + j)}
                >
                  {a.icon}
                  {a.label}
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
