import { Icon } from './Icon';
import type { ReactNode } from 'react';
import styles from './Tag.module.css';

type Tone = 'neutral' | 'positive' | 'pending';

export function Tag({ children, tone = 'neutral' }: { children: ReactNode; tone?: Tone }) {
  return (
    <span className={styles.tag} data-tone={tone}>
      {tone !== 'neutral' && <Icon name={tone === 'positive' ? 'confirmed' : 'draft'} size={14} />}
      {children}
    </span>
  );
}
