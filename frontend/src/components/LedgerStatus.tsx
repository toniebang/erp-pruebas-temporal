import type { ReactNode } from 'react';
import { Icon, type IconName } from './Icon';
import styles from './LedgerStatus.module.css';

const symbols = {
  active: 'journal',
  inactive: 'closedBook',
  confirmed: null,
  reversal: 'reversal',
  issued: 'signedFile',
  registered: 'stamp',
  draft: 'edit',
} as const satisfies Record<string, IconName | null>;

export function LedgerStatus({
  state,
  children,
}: {
  state: keyof typeof symbols;
  children: ReactNode;
}) {
  const icon = symbols[state];
  return (
    <span className={styles.status} data-state={state}>
      {icon ? (
        <Icon name={icon} size={16} />
      ) : (
        <svg
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeLinecap="round"
          aria-hidden="true"
        >
          <path d="M1.5 6h13" />
          <path d="M1.5 10h13" strokeWidth="2" />
        </svg>
      )}
      {children}
    </span>
  );
}
