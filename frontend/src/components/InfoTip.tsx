import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Icon } from './Icon';
import styles from './InfoTip.module.css';

/** Icono de información junto a un título: al pulsarlo muestra la explicación. */
export function InfoTip({ text }: { text: string }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const wrapper = useRef<HTMLSpanElement>(null);
  const id = useId();

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  return (
    <span ref={wrapper} className={styles.wrapper}>
      <button
        type="button"
        className={styles.button}
        aria-label={t('list.about')}
        aria-expanded={open}
        aria-controls={id}
        title={open ? undefined : text}
        onClick={() => setOpen(!open)}
      >
        <Icon name="info" size={16} />
      </button>
      <span id={id} role="note" className={styles.text} hidden={!open}>
        {text}
      </span>
    </span>
  );
}
