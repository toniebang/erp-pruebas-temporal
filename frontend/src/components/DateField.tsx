import {
  type CSSProperties,
  type FocusEvent,
  type KeyboardEvent,
  type Ref,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { useTranslation } from 'react-i18next';
import { type ChevronProps, type ClassNames, DayPicker, type Matcher } from 'react-day-picker';
import { enGB, es, fr } from 'react-day-picker/locale';
import { asLanguage, type Language } from '../i18n/languages';
import { formatDate } from '../format/date';
import { isValidIsoDate } from '../format/today';
import { intlLocale } from '../format/locale';
import { useBusinessToday } from '../format/useBusinessToday';
import { Icon } from './Icon';
import {
  datePattern,
  isoToLocalDate,
  isoToText,
  localDateToIso,
  type ParsedDate,
  parseDateText,
} from './dateText';
import fieldStyles from './Field.module.css';
import styles from './DateField.module.css';
import { useInListBar } from './listBarContext';

export interface DateFieldProps {
  label: string;
  /** Fecha ISO «AAAA-MM-DD» o vacía, como la del antiguo `<input type="date">`. */
  value: string;
  /**
   * Recibe la fecha ISO cuando lo escrito es una fecha real, '' si el campo está vacío y
   * el texto tal cual si lo escrito no es una fecha: el formulario debe validarlo con
   * `isValidIsoDate` y no tratarlo como vacío.
   */
  onChange: (value: string) => void;
  /** Límites ISO incluidos: los días de fuera salen desactivados y se avisan al escribirlos. */
  min?: string | undefined;
  max?: string | undefined;
  required?: boolean | undefined;
  disabled?: boolean | undefined;
  error?: string | null | undefined;
  hint?: string | undefined;
  hideLabel?: boolean;
  name?: string | undefined;
  id?: string | undefined;
  className?: string | undefined;
  'aria-invalid'?: boolean | undefined;
  ref?: Ref<HTMLInputElement>;
}

const DAY_PICKER_LOCALES = { es, fr, en: enGB } satisfies Record<Language, unknown>;

/** Altura aproximada del calendario, para decidir si cabe debajo del campo. */
const POPOVER_HEIGHT = 380;
const POPOVER_WIDTH = 304;

type LocalError = { kind: 'format' } | { kind: 'min' } | { kind: 'max' } | null;

const calendarClassNames = definedOnly({
  root: styles.calendar,
  months: styles.months,
  month: styles.month,
  month_caption: styles.caption,
  dropdowns: styles.dropdowns,
  dropdown_root: styles.dropdownRoot,
  dropdown: styles.dropdown,
  months_dropdown: styles.monthsDropdown,
  years_dropdown: styles.yearsDropdown,
  caption_label: styles.captionLabel,
  nav: styles.nav,
  button_previous: styles.navButton,
  button_next: styles.navButton,
  chevron: styles.chevron,
  month_grid: styles.grid,
  weekdays: styles.weekdays,
  weekday: styles.weekday,
  weeks: styles.weeks,
  week: styles.week,
  day: styles.day,
  day_button: styles.dayButton,
  today: styles.today,
  selected: styles.selected,
  disabled: styles.disabled,
  outside: styles.outside,
  hidden: styles.hidden,
});

/** Las clases de un CSS Module pueden ser `undefined` para TypeScript: se descartan. */
function definedOnly(map: Record<string, string | undefined>): Partial<ClassNames> {
  return Object.fromEntries(
    Object.entries(map).filter((entry): entry is [string, string] => entry[1] !== undefined),
  );
}

function CalendarChevron({ orientation, className }: ChevronProps) {
  const name =
    orientation === 'left'
      ? 'chevronLeft'
      : orientation === 'right'
        ? 'chevronRight'
        : 'chevronDown';
  return <Icon name={name} size={16} className={className} />;
}

/**
 * Lo que el campo entrega al formulario: la fecha ISO si lo escrito es una fecha, '' si
 * está vacío y, si no es una fecha, el texto tal cual. Así un campo opcional mal escrito
 * no llega como «vacío» (que en una compra significa «hoy»): el formulario lo rechaza con
 * su `isValidIsoDate` (revisión de seguridad, M1).
 */
function emitted(parsed: ParsedDate, text: string): string {
  if (parsed.kind === 'valid') return parsed.iso;
  return parsed.kind === 'empty' ? '' : text.trim();
}

function rangeError(iso: string, min: string | undefined, max: string | undefined): LocalError {
  if (min && iso < min) return { kind: 'min' };
  if (max && iso > max) return { kind: 'max' };
  return null;
}

/**
 * Campo de fecha (docs/diseno.md, «Campo de fecha»): se escribe en el formato del idioma
 * (DD/MM/AAAA en es, fr y en-GB) o se elige en un calendario pegado al campo. Mantiene
 * la API de valor del `<input type="date">`: cadena ISO o vacía.
 */
export function DateField({
  label,
  value,
  onChange,
  min,
  max,
  required,
  disabled,
  error,
  hint,
  hideLabel = false,
  name,
  id,
  className,
  'aria-invalid': ariaInvalid,
  ref,
}: DateFieldProps) {
  const { t, i18n } = useTranslation();
  const inListBar = useInListBar();
  const language = asLanguage(i18n.language);
  const locale = intlLocale(language);
  const today = useBusinessToday();
  const generatedId = useId();
  const inputId = id ?? generatedId;
  const labelId = `${inputId}-label`;
  const formatId = `${inputId}-format`;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const popoverId = `${inputId}-calendar`;

  // Un valor que no es ISO es un texto mal escrito que el formulario conserva: se muestra tal cual.
  const shown = (current: string) =>
    isValidIsoDate(current) ? isoToText(current, locale) : current;
  const [text, setText] = useState(() => shown(value));
  // Sincronía con el valor de fuera: si cambia por otra vía (periodo rápido, borrador
  // recuperado) o cambia el idioma, se reescribe el texto; si es el eco de lo que se
  // acaba de escribir, se respeta lo tecleado.
  const [synced, setSynced] = useState({ value, locale });
  if (synced.value !== value || synced.locale !== locale) {
    setSynced({ value, locale });
    if (synced.locale !== locale || emitted(parseDateText(text, locale), text) !== value) {
      setText(shown(value));
    }
  }
  const [localError, setLocalError] = useState<LocalError>(null);
  const [open, setOpen] = useState(false);
  const [month, setMonth] = useState<Date>(() => new Date());
  const [position, setPosition] = useState<CSSProperties>({});

  const wrapperRef = useRef<HTMLDivElement>(null);
  const controlRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const popoverRef = useRef<HTMLDivElement>(null);

  const pattern = datePattern(locale);
  const formatText = pattern.order
    .map((part) => t(`dateField.parts.${part}`))
    .join(pattern.separator);

  const minDate = min ? isoToLocalDate(min) : undefined;
  const maxDate = max ? isoToLocalDate(max) : undefined;
  const todayDate = isoToLocalDate(today);
  const selected = isoToLocalDate(value);
  const todayAllowed = rangeError(today, min, max) === null;

  // Errores: el de formato lo sabe mejor el campo (el formulario solo ve un valor vacío);
  // el de rango, mejor el formulario (p. ej. «el storno no puede ir a otro ejercicio»).
  const localMessage =
    localError === null
      ? null
      : localError.kind === 'format'
        ? t('dateField.errors.format', {
            pattern: formatText,
            example: formatDate(today, locale),
          })
        : localError.kind === 'min' && min
          ? t('dateField.errors.min', { date: formatDate(min, locale) })
          : max
            ? t('dateField.errors.max', { date: formatDate(max, locale) })
            : null;
  const shownError = localError?.kind === 'format' ? localMessage : (error ?? localMessage);
  const errorId = shownError ? `${inputId}-error` : undefined;
  const describedBy = [formatId, hintId, errorId].filter(Boolean).join(' ');
  const invalid = ariaInvalid ?? (shownError ? true : undefined);

  const setInputRef = (node: HTMLInputElement | null) => {
    inputRef.current = node;
    if (typeof ref === 'function') ref(node);
    else if (ref) ref.current = node;
  };

  const close = (returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) inputRef.current?.focus();
  };

  const openCalendar = () => {
    if (disabled) return;
    const shown = selected ?? todayDate ?? new Date();
    const clamped =
      minDate && shown < minDate ? minDate : maxDate && shown > maxDate ? maxDate : shown;
    setMonth(new Date(clamped.getFullYear(), clamped.getMonth(), 1));
    setOpen(true);
  };

  const choose = (iso: string) => {
    setText(isoToText(iso, locale));
    setLocalError(rangeError(iso, min, max));
    onChange(iso);
    close(true);
  };

  // Posición fija junto al campo: así no lo recorta un diálogo con desplazamiento.
  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = controlRef.current?.getBoundingClientRect();
      if (!rect) return;
      const height = popoverRef.current?.offsetHeight || POPOVER_HEIGHT;
      const width = popoverRef.current?.offsetWidth || POPOVER_WIDTH;
      const below = rect.bottom + 4 + height <= window.innerHeight || rect.top < height + 4;
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      setPosition(
        below ? { top: rect.bottom + 4, left } : { top: Math.max(8, rect.top - height - 4), left },
      );
    };
    place();
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    return () => {
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
    };
  }, [open]);

  // Un clic fuera del campo y del calendario lo cierra.
  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapperRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const onInputKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.altKey && event.key === 'ArrowDown') {
      event.preventDefault();
      openCalendar();
    } else if (event.key === 'Escape' && open) {
      // No cierra el diálogo que contiene el campo, solo el calendario.
      event.preventDefault();
      event.stopPropagation();
      close(true);
    }
  };

  // Las teclas del calendario no llegan al formulario (Intro en el selector de año no
  // debe saltar al campo siguiente) ni al diálogo que lo contiene (Esc).
  const onPopoverKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    event.stopPropagation();
    if (event.key === 'Escape') {
      event.preventDefault();
      close(true);
    }
  };

  // El foco sale del campo y del calendario (Tab): se cierra.
  const onWrapperBlur = (event: FocusEvent<HTMLDivElement>) => {
    const next = event.relatedTarget as Node | null;
    if (open && next && !wrapperRef.current?.contains(next)) setOpen(false);
  };

  const onInputBlur = () => {
    const parsed = parseDateText(text, locale);
    if (parsed.kind === 'valid') {
      setText(isoToText(parsed.iso, locale));
      setLocalError(rangeError(parsed.iso, min, max));
    } else {
      setLocalError(parsed.kind === 'invalid' ? { kind: 'format' } : null);
    }
  };

  const disabledDays: Matcher[] = [];
  if (minDate) disabledDays.push({ before: minDate });
  if (maxDate) disabledDays.push({ after: maxDate });
  const anchor = todayDate ?? new Date();
  const startMonth = minDate ?? new Date(anchor.getFullYear() - 30, 0, 1);
  const endMonth = maxDate ?? new Date(anchor.getFullYear() + 10, 11, 1);

  return (
    <div
      ref={wrapperRef}
      className={[fieldStyles.field, styles.wrapper, className].filter(Boolean).join(' ')}
      onBlur={onWrapperBlur}
    >
      <label
        id={labelId}
        className={hideLabel ? 'visually-hidden' : fieldStyles.label}
        htmlFor={inputId}
      >
        {label}
      </label>
      <div ref={controlRef} className={styles.control}>
        <input
          ref={setInputRef}
          id={inputId}
          name={name}
          type="text"
          inputMode="numeric"
          autoComplete="off"
          spellCheck={false}
          placeholder={inListBar ? label : formatText}
          title={inListBar ? `${label} (${formatText})` : undefined}
          className={`${fieldStyles.input} ${styles.input}`}
          value={text}
          required={required}
          disabled={disabled}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          onChange={(event) => {
            const next = event.target.value;
            setText(next);
            setLocalError(null);
            const iso = emitted(parseDateText(next, locale), next);
            if (iso !== value) onChange(iso);
          }}
          onBlur={onInputBlur}
          onKeyDown={onInputKeyDown}
        />
        <button
          type="button"
          className={styles.trigger}
          aria-label={t('dateField.open')}
          title={t('dateField.openTitle')}
          aria-describedby={labelId}
          aria-haspopup="dialog"
          aria-expanded={open}
          aria-controls={open ? popoverId : undefined}
          disabled={disabled}
          tabIndex={-1}
          onClick={() => (open ? close(true) : openCalendar())}
        >
          <Icon name="calendar" size={18} />
        </button>
      </div>
      <span id={formatId} className="visually-hidden">
        {t('dateField.format', { pattern: formatText })}
      </span>
      {open && (
        <div
          ref={popoverRef}
          id={popoverId}
          role="dialog"
          aria-label={t('dateField.calendar')}
          aria-describedby={labelId}
          className={styles.popover}
          style={position}
          onKeyDown={onPopoverKeyDown}
        >
          <DayPicker
            mode="single"
            required
            selected={selected}
            onSelect={(date: Date) => choose(localDateToIso(date))}
            month={month}
            onMonthChange={setMonth}
            startMonth={startMonth}
            endMonth={endMonth}
            captionLayout="dropdown"
            disabled={disabledDays}
            locale={DAY_PICKER_LOCALES[language]}
            {...(todayDate ? { today: todayDate } : {})}
            weekStartsOn={1}
            showOutsideDays
            fixedWeeks
            autoFocus
            classNames={calendarClassNames}
            components={{ Chevron: CalendarChevron }}
          />
          <div className={styles.footer}>
            <button
              type="button"
              className={styles.todayButton}
              disabled={!todayAllowed}
              onClick={() => choose(today)}
            >
              {t('dateField.today')}
            </button>
          </div>
        </div>
      )}
      {hint && (
        <p id={hintId} className={fieldStyles.hint}>
          {hint}
        </p>
      )}
      {shownError && (
        <p id={errorId} className={fieldStyles.error}>
          {shownError}
        </p>
      )}
    </div>
  );
}
