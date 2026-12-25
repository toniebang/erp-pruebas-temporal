import {
  type CSSProperties,
  type KeyboardEvent,
  type Ref,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react';
import fieldStyles from './Field.module.css';
import { useInListBar } from './listBarContext';
import styles from './Combobox.module.css';

export interface ComboboxOption {
  value: string;
  /** Texto que queda en el campo al elegirla («411 Clientes»). */
  label: string;
  /** Aclaración en la lista («exige tercero»). */
  detail?: string | undefined;
}

export interface ComboboxProps {
  label: string;
  /** Etiqueta solo para lectores de pantalla (celdas de una tabla de líneas). */
  hideLabel?: boolean;
  /** Texto escrito en el campo. */
  inputValue: string;
  openOnFocus?: boolean;
  placeholder?: string;
  maxLength?: number;
  onReachEnd?: (() => void) | undefined;
  loadingMore?: boolean;
  onInputChange: (text: string) => void;
  /** Opciones ya filtradas por quien usa el componente (en local o en el servidor). */
  options: readonly ComboboxOption[];
  onSelect: (option: ComboboxOption) => void;
  /** Texto de la lista cuando no hay opciones («Ninguna cuenta coincide»). */
  emptyText: string;
  /** Mientras se buscan las opciones («Buscando terceros…»). */
  loadingText?: string | undefined;
  loading?: boolean;
  hint?: string | undefined;
  error?: string | null | undefined;
  disabled?: boolean;
  ref?: Ref<HTMLInputElement>;
}

/**
 * Campo con lista de sugerencias (patrón combobox de WAI-ARIA): se escribe, la lista se
 * filtra, flechas para moverse, Intro para elegir y Esc para cerrar. La lista no
 * atrapa el foco: el foco se queda en el campo y la opción activa se anuncia con
 * `aria-activedescendant`.
 */
export function Combobox({
  label,
  hideLabel = false,
  inputValue,
  openOnFocus = true,
  placeholder,
  maxLength,
  onReachEnd,
  loadingMore = false,
  onInputChange,
  options,
  onSelect,
  emptyText,
  loadingText,
  loading = false,
  hint,
  error,
  disabled = false,
  ref,
}: ComboboxProps) {
  const inListBar = useInListBar();
  const id = useId();
  const listId = `${id}-list`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(' ') || undefined;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const optionId = (index: number) => `${id}-option-${String(index)}`;
  const activeIndex = active < options.length ? active : -1;
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [position, setPosition] = useState<CSSProperties>({});
  const setInput = useCallback(
    (element: HTMLInputElement | null) => {
      inputRef.current = element;
      if (typeof ref === 'function') ref(element);
      else if (ref) ref.current = element;
    },
    [ref],
  );
  const showList = open && !disabled;
  const listRef = useRef<HTMLUListElement>(null);
  useEffect(() => {
    if (!showList || loading) return;
    const list = listRef.current;
    if (!list) return;
    if (activeIndex < 0) {
      list.scrollTop = 0;
      return;
    }
    const item = list.children.item(activeIndex);
    if (!(item instanceof HTMLElement)) return;
    if (item.offsetTop < list.scrollTop) list.scrollTop = item.offsetTop;
    else if (item.offsetTop + item.offsetHeight > list.scrollTop + list.clientHeight)
      list.scrollTop = item.offsetTop + item.offsetHeight - list.clientHeight;
  }, [activeIndex, showList, loading]);

  // La lista va en `position: fixed` junto al campo: dentro de una tabla que se desplaza
  // en horizontal (`overflow-x: auto`) quedaría recortada.
  useEffect(() => {
    if (!showList) return;
    const place = () => {
      const rect = inputRef.current?.getBoundingClientRect();
      if (!rect) return;
      setPosition({ top: rect.bottom + 4, left: rect.left, minWidth: rect.width });
    };
    place();
    window.addEventListener('scroll', place, true);
    window.addEventListener('resize', place);
    return () => {
      window.removeEventListener('scroll', place, true);
      window.removeEventListener('resize', place);
    };
  }, [showList]);

  const choose = (option: ComboboxOption) => {
    onSelect(option);
    setOpen(false);
    setActive(-1);
  };

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        setOpen(true);
        if (onReachEnd && options.length && activeIndex >= options.length - 2) {
          onReachEnd();
          if (activeIndex === options.length - 1) break;
        }
        setActive(options.length === 0 ? -1 : (activeIndex + 1) % options.length);
        break;
      case 'ArrowUp':
        event.preventDefault();
        setOpen(true);
        setActive(options.length === 0 ? -1 : (activeIndex - 1 + options.length) % options.length);
        break;
      case 'Enter': {
        // Mientras se buscan las opciones, las que hay son de lo escrito antes: no se eligen.
        const option = open && !loading && activeIndex >= 0 ? options[activeIndex] : undefined;
        if (option) {
          // Intro elige la opción y no pasa al siguiente campo ni envía el formulario.
          event.preventDefault();
          choose(option);
        }
        break;
      }
      case 'Escape':
        if (open) {
          event.preventDefault();
          event.stopPropagation();
          setOpen(false);
          setActive(-1);
        }
        break;
      default:
        break;
    }
  };

  return (
    <div className={`${fieldStyles.field} ${styles.combobox}`}>
      <label className={hideLabel ? 'visually-hidden' : fieldStyles.label} htmlFor={id}>
        {label}
      </label>
      <input
        ref={setInput}
        id={id}
        type="text"
        role="combobox"
        className={fieldStyles.input}
        autoComplete="off"
        placeholder={placeholder ?? (inListBar ? label : undefined)}
        maxLength={maxLength}
        onClick={() => setOpen(true)}
        aria-autocomplete="list"
        aria-expanded={showList}
        aria-controls={listId}
        aria-activedescendant={showList && activeIndex >= 0 ? optionId(activeIndex) : undefined}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        disabled={disabled}
        value={inputValue}
        onChange={(event) => {
          onInputChange(event.target.value);
          setOpen(true);
          // Al escribir se marca la primera sugerencia: «411» + Intro elige la 411.
          setActive(event.target.value.trim() === '' ? -1 : 0);
        }}
        onFocus={() => {
          if (openOnFocus) setOpen(true);
        }}
        onBlur={() => {
          setOpen(false);
          setActive(-1);
        }}
        onKeyDown={onKeyDown}
      />
      {/* La lista existe siempre (aria-controls apunta a ella); solo se ve abierta. */}
      <ul
        id={listId}
        role="listbox"
        ref={listRef}
        onScroll={(event) => {
          const list = event.currentTarget;
          if (showList && !loading && list.scrollHeight - list.scrollTop - list.clientHeight < 60)
            onReachEnd?.();
        }}
        aria-label={label}
        className={styles.list}
        style={position}
        hidden={!showList}
      >
        {loading && loadingText ? (
          <li className={styles.message} role="presentation">
            {loadingText}
          </li>
        ) : options.length === 0 ? (
          <li className={styles.message} role="presentation">
            {emptyText}
          </li>
        ) : (
          options.map((option, index) => (
            <li
              key={option.value}
              id={optionId(index)}
              role="option"
              aria-selected={index === activeIndex}
              className={
                index === activeIndex ? `${styles.option} ${styles.active}` : styles.option
              }
              // mousedown: elegir antes de que el campo pierda el foco y cierre la lista.
              onMouseDown={(event) => {
                event.preventDefault();
                choose(option);
              }}
            >
              <span>{option.label}</span>
              {option.detail && <span className={styles.detail}>{option.detail}</span>}
            </li>
          ))
        )}
        {loadingMore && (
          <li className={styles.message} role="presentation">
            {loadingText}
          </li>
        )}
      </ul>
      {hint && (
        <p id={hintId} className={fieldStyles.hint}>
          {hint}
        </p>
      )}
      {error && (
        <p id={errorId} className={fieldStyles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
