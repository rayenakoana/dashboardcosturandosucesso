import { useEffect, useRef, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";

type DatePickerProps = {
  label: string;
  value: string;
  onChange: (date: string) => void;
  min?: string;
  max?: string;
  align?: "start" | "end";
};

const WEEKDAYS = ["D", "S", "T", "Q", "Q", "S", "S"];
const MONTHS = [
  "janeiro", "fevereiro", "março", "abril", "maio", "junho",
  "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
];

function parseISO(value: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const date = Number(match[3]);
  const parsed = new Date(year, month - 1, date, 12);
  if (parsed.getFullYear() !== year || parsed.getMonth() !== month - 1 || parsed.getDate() !== date) return null;
  return parsed;
}

function toISO(date: Date) {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

function formatDate(value: string) {
  const date = parseISO(value);
  return date ? date.toLocaleDateString("pt-BR") : "dd/mm/aaaa";
}

export function InstagramExecutiveDatePicker({
  label, value, onChange, min, max, align = "start",
}: DatePickerProps) {
  const [open, setOpen] = useState(false);
  const [visibleMonth, setVisibleMonth] = useState(() => {
    const initial = parseISO(value) ?? new Date();
    return new Date(initial.getFullYear(), initial.getMonth(), 1, 12);
  });
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: PointerEvent) {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  function toggle() {
    if (!open) {
      const initial = parseISO(value) ?? new Date();
      setVisibleMonth(new Date(initial.getFullYear(), initial.getMonth(), 1, 12));
    }
    setOpen(current => !current);
  }

  function selectDate(date: Date) {
    const selected = toISO(date);
    if ((min && selected < min) || (max && selected > max)) return;
    onChange(selected);
    setOpen(false);
    triggerRef.current?.focus();
  }

  const today = toISO(new Date());
  const firstDay = new Date(visibleMonth.getFullYear(), visibleMonth.getMonth(), 1, 12);
  const cells = Array.from({ length: 42 }, (_, index) =>
    new Date(firstDay.getFullYear(), firstDay.getMonth(), index - firstDay.getDay() + 1, 12)
  );
  const todayAllowed = (!min || today >= min) && (!max || today <= max);

  return (
    <div className={`cs-ig26__calendar-field cs-ig26__calendar-field--${align}`} ref={rootRef}>
      <button
        type="button"
        className={`cs-ig26__calendar-trigger${open ? " is-open" : ""}${value ? " has-value" : ""}`}
        ref={triggerRef}
        onClick={toggle}
        aria-label={`${label}: ${value ? formatDate(value) : "não definida"}`}
        aria-expanded={open}
        aria-haspopup="dialog"
      >
        <span>{formatDate(value)}</span>
        <CalendarDays size={15} aria-hidden="true" />
      </button>
      {open && (
        <div className="cs-ig26__calendar-popover" role="dialog" aria-label={`Calendário de ${label.toLowerCase()}`}>
          <div className="cs-ig26__calendar-heading">
            <button type="button" aria-label="Mês anterior" onClick={() => setVisibleMonth(new Date(firstDay.getFullYear(), firstDay.getMonth() - 1, 1, 12))}>
              <ChevronLeft size={16}/>
            </button>
            <strong>{MONTHS[firstDay.getMonth()]} de {firstDay.getFullYear()}</strong>
            <button type="button" aria-label="Próximo mês" onClick={() => setVisibleMonth(new Date(firstDay.getFullYear(), firstDay.getMonth() + 1, 1, 12))}>
              <ChevronRight size={16}/>
            </button>
          </div>
          <div className="cs-ig26__calendar-weekdays">
            {WEEKDAYS.map((name, i) => <span key={i} aria-hidden="true">{name}</span>)}
          </div>
          <div className="cs-ig26__calendar-days">
            {cells.map(date => {
              const iso = toISO(date);
              const disabled = Boolean((min && iso < min) || (max && iso > max));
              const outside = date.getMonth() !== firstDay.getMonth();
              const classes = [
                outside ? "is-outside" : "",
                iso === value ? "is-selected" : "",
                iso === today ? "is-today" : "",
              ].filter(Boolean).join(" ");
              return <button
                key={iso}
                type="button"
                className={classes}
                onClick={() => selectDate(date)}
                disabled={disabled}
                aria-pressed={iso === value}
                aria-label={date.toLocaleDateString("pt-BR", { day: "numeric", month: "long", year: "numeric" })}
              >{date.getDate()}</button>;
            })}
          </div>
          <div className="cs-ig26__calendar-footer">
            <span>{label}</span>
            <button type="button" disabled={!todayAllowed} onClick={() => selectDate(new Date())}>Hoje</button>
          </div>
        </div>
      )}
    </div>
  );
}
