import { type KeyboardEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { Icon } from '../components/Icon';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { NEW_PURCHASE_INVOICE_PATH } from '../purchases/links';
import { NEW_SALES_INVOICE_PATH } from '../sales/links';
import styles from './NewInvoice.module.css';

const ITEM = '[role="menuitem"]';

/**
 * «Nueva factura» en la barra superior (docs/diseno.md, «Acción rápida de la barra
 * superior»): despliega, pegado al botón, un menú con venta o compra. Solo para quien
 * puede crear facturas de venta o de compra, y cada opción solo si su rol puede crearla.
 * Menú accesible como el de Ajustes: flechas, Inicio/Fin, Esc cierra y devuelve el foco
 * al botón; un clic fuera o Tab lo cierran.
 */
export function NewInvoiceButton() {
  const { t } = useTranslation();
  const company = useCompany();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const id = useId();
  const menuId = id + 'menu';

  useEffect(() => {
    if (!open) return;
    // El foco empieza en la primera opción disponible.
    menuRef.current?.querySelector<HTMLElement>(ITEM + ':not([aria-disabled="true"])')?.focus();
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target as Node;
      if (!menuRef.current?.contains(target) && !buttonRef.current?.contains(target)) {
        setOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [open]);

  const canSell = can(company.role, 'manageSalesInvoice');
  const canBuy = can(company.role, 'managePurchaseInvoice');
  if (!canSell && !canBuy) return null;

  const close = (returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) buttonRef.current?.focus();
  };

  const go = (path: string) => {
    close(false);
    void navigate(path);
  };

  const onMenuKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>(ITEM) ?? []);
    const index = items.indexOf(document.activeElement as HTMLElement);
    const focusAt = (next: number) => items[(next + items.length) % items.length]?.focus();
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        focusAt(index + 1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focusAt(index - 1);
        break;
      case 'Home':
        event.preventDefault();
        focusAt(0);
        break;
      case 'End':
        event.preventDefault();
        focusAt(items.length - 1);
        break;
      case 'Escape':
        event.preventDefault();
        close(true);
        break;
      case 'Tab':
        setOpen(false);
        break;
    }
  };

  const action = t('newInvoice.action');
  const object = t('newInvoice.object');
  const label = `${action} ${object}`;
  return (
    <div className={styles.wrapper}>
      <button
        ref={buttonRef}
        type="button"
        className={styles.button}
        title={label}
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        onClick={() => setOpen((value) => !value)}
      >
        <span className={styles.icon}>
          <Icon name="invoice" size={22} />
        </span>
        <span className={styles.caption}>
          {action}
          <strong>{object}</strong>
        </span>
      </button>
      {open && (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={label}
          className={styles.menu}
          onKeyDown={onMenuKeyDown}
        >
          {canSell && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={styles.option}
              aria-labelledby={id + 'sale'}
              aria-describedby={id + 'sale-text'}
              onClick={() => go(NEW_SALES_INVOICE_PATH)}
            >
              <span className={styles.optionIcon} aria-hidden="true">
                <Icon name="sales" size={20} />
              </span>
              <span className={styles.optionBody}>
                <span id={id + 'sale'} className={styles.optionTitle}>
                  {t('newInvoice.sale.title')}
                </span>
                <span id={id + 'sale-text'} className={styles.optionText}>
                  {t('newInvoice.sale.description')}
                </span>
              </span>
            </button>
          )}
          {canBuy && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={styles.option}
              aria-labelledby={id + 'purchase'}
              aria-describedby={id + 'purchase-text'}
              onClick={() => go(NEW_PURCHASE_INVOICE_PATH)}
            >
              <span className={styles.optionIcon} aria-hidden="true">
                <Icon name="purchases" size={20} />
              </span>
              <span className={styles.optionBody}>
                <span id={id + 'purchase'} className={styles.optionTitle}>
                  {t('newInvoice.purchase.title')}
                </span>
                <span id={id + 'purchase-text'} className={styles.optionText}>
                  {t('newInvoice.purchase.description')}
                </span>
              </span>
            </button>
          )}
        </div>
      )}
    </div>
  );
}
