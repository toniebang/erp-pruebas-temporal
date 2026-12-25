import { History } from 'lucide-react';
import { useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { Icon } from '../components/Icon';
import { SafeText } from '../components/SafeText';
import { useRecentDocuments } from '../data/recentDocuments';
import { entryPath } from '../entries/links';
import { purchaseInvoicePath } from '../purchases/links';
import { salesInvoicePath } from '../sales/links';
import styles from './RecentActivity.module.css';
import bar from './TopBar.module.css';

const paths = { entries: entryPath, purchases: purchaseInvoicePath, sales: salesInvoicePath };

export function RecentActivity() {
  const { t } = useTranslation();
  const { documents, clear } = useRecentDocuments();
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const id = useId();
  const title = t('recent.title');
  useEffect(() => {
    if (!open) return;
    const list = panel.current;
    if (list && list.getBoundingClientRect().bottom > window.innerHeight) {
      list.scrollIntoView({ block: 'nearest' });
    }
    const outside = (event: PointerEvent) => {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('pointerdown', outside);
    return () => document.removeEventListener('pointerdown', outside);
  }, [open]);

  return (
    <div
      ref={root}
      className={styles.wrapper}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false);
      }}
      onKeyDown={(event) => {
        if (open && event.key === 'Escape') {
          event.stopPropagation();
          setOpen(false);
          trigger.current?.focus();
        }
      }}
    >
      <button
        type="button"
        ref={trigger}
        title={title}
        aria-label={title}
        className={styles.button}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
      >
        <span className={styles.icon}>
          <History size={22} aria-hidden="true" />
        </span>
        <span className={styles.caption}>
          {t('recent.first')}
          <strong>{t('recent.second')}</strong>
        </span>
      </button>
      {open && (
        <section ref={panel} id={id} aria-label={title} className={`${styles.menu} ${bar.recent}`}>
          <div className={bar.recentHeader}>
            <strong>{title}</strong>
            {documents.length > 0 && (
              <button
                type="button"
                onClick={() => {
                  trigger.current?.focus();
                  clear();
                }}
              >
                {t('recent.clear')}
              </button>
            )}
          </div>
          {documents.length === 0 && <p>{t('recent.empty')}</p>}
          {documents.map(({ kind, id, number }) => (
            <Link
              key={kind + id}
              className={styles.option}
              to={paths[kind](id)}
              onClick={() => setOpen(false)}
            >
              <Icon name={kind} size={18} />
              <span className={styles.optionBody}>
                <span className={styles.optionText}>{t(`recent.${kind}`)}</span>
                <span className={styles.optionTitle}>
                  <SafeText text={number ?? t('recent.draft', { id })} />
                </span>
              </span>
              <Icon name="arrowRight" size={15} />
            </Link>
          ))}
        </section>
      )}
    </div>
  );
}
