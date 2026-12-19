import React, { useEffect, useId, useRef, useState } from "react";
import { Check, ChevronsUpDown, Search } from "lucide-react";

export type Option = {
  value: string;
  label: string;
  description?: string;
  meta?: string;
  group?: string;
  leading?: React.ReactNode;
};

export type Action = { label: string; icon?: React.ReactNode; run: () => void };

// A button that opens a list of choices, searchable when the list is long enough to need it.
// Keyboard: Enter or arrow keys open it, arrows move, Enter picks, Escape closes.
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
    } else if (
      e.key === "Enter" &&
      (searchable || e.target !== button.current)
    ) {
      e.preventDefault();
      choose(active);
    }
  }

  let lastGroup: string | undefined;
  return (
    <div className={"combobox " + className} ref={root} onKeyDown={keys}>
      <button
        type="button"
        ref={button}
        className="combobox-trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={label}
        data-value={value}
        aria-controls={open ? id : undefined}
        disabled={disabled}
        onClick={() => setOpen(!open)}
      >
        {trigger ?? (
          <span className="combobox-value">
            {selected?.leading}
            <span>{selected?.label || value || placeholder}</span>
          </span>
        )}
        <ChevronsUpDown size={15} strokeWidth={1.75} aria-hidden="true" />
      </button>
      {open && (
        <div className="combobox-panel">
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
                  data-index={shown.length + j}
                  className={shown.length + j === active ? "active" : ""}
                  onMouseEnter={() => setActive(shown.length + j)}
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

// A "…" button that opens a short list of actions.
export function Menu({
  label,
  items,
  icon,
}: {
  label: string;
  icon: React.ReactNode;
  items: {
    label: string;
    run: () => void;
    disabled?: boolean;
    danger?: boolean;
  }[];
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const first = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    first.current?.focus();
    const close = (e: MouseEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  function keys(e: React.KeyboardEvent) {
    const buttons = [
      ...(root.current?.querySelectorAll<HTMLButtonElement>(
        "[role=menuitem]:not(:disabled)",
      ) ?? []),
    ];
    const at = buttons.indexOf(document.activeElement as HTMLButtonElement);
    if (e.key === "Escape") {
      setOpen(false);
      root.current?.querySelector<HTMLButtonElement>(".menu-trigger")?.focus();
    } else if (e.key === "ArrowDown" && open) {
      e.preventDefault();
      buttons[Math.min(buttons.length - 1, at + 1)]?.focus();
    } else if (e.key === "ArrowUp" && open) {
      e.preventDefault();
      buttons[Math.max(0, at - 1)]?.focus();
    }
  }
  return (
    <div className="menu" ref={root} onKeyDown={keys}>
      <button
        type="button"
        className="menu-trigger"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {icon}
      </button>
      {open && (
        <div role="menu" className="menu-panel" aria-label={label}>
          {items.map((item, i) => (
            <button
              type="button"
              role="menuitem"
              key={item.label}
              ref={i === 0 ? first : undefined}
              disabled={item.disabled}
              className={item.danger ? "danger" : ""}
              onClick={() => {
                setOpen(false);
                item.run();
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
