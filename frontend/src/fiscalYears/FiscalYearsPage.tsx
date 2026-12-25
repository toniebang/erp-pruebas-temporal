import { useSearchParams } from 'react-router';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { CompanyMembership } from '../api/contract';
import { Notice } from '../components/Notice';
import { ListBar } from '../components/ListBar';
import { AddButton } from '../components/AddButton';
import { ListHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { can } from '../company/permissions';
import { useCompany } from '../company/useCompany';
import { useFiscalYears } from '../data/accountingQueries';
import { useFormat } from '../format/useFormat';
import { CreateFiscalYearDialog } from './CreateFiscalYearDialog';
import { FiscalYearSection } from './FiscalYearSection';
import { useBusinessToday } from '../format/useBusinessToday';
import { fiscalYearContaining } from './fiscalYears';
import styles from './FiscalYears.module.css';

/**
 * «Periodos y cierres»: ejercicios de la empresa y sus periodos. En F2 solo lectura de
 * los periodos y alta de ejercicios; bloquear y cerrar llegan en F7 a esta pantalla.
 */
export function FiscalYearsPage() {
  const company = useCompany();
  return <FiscalYears key={company.id} company={company} />;
}

function FiscalYears({ company }: { company: CompanyMembership }) {
  const { t } = useTranslation();
  const format = useFormat();
  const query = useFiscalYears(company.id);
  const [creating, setCreating] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const canCreate = can(company.role, 'createFiscalYear');
  const today = useBusinessToday();
  const [params] = useSearchParams();

  return (
    <section className={styles.page}>
      <ListHeader title={t('fiscal.title')} intro={t('fiscal.intro')} />
      <ListBar
        actions={
          canCreate && query.data !== undefined ? (
            <AddButton
              label={t('fiscal.create')}
              onClick={() => {
                setMessage(null);
                setCreating(true);
              }}
            />
          ) : undefined
        }
      />
      {message && <Notice variant="success">{message}</Notice>}
      <QueryBoundary
        query={query}
        loadingText={t('fiscal.loading')}
        errorTitle={t('fiscal.loadError')}
      >
        {(years) => {
          if (years.length === 0) {
            return (
              <div className={styles.empty}>
                <h2>{t('fiscal.empty.title')}</h2>
                <p>{t('fiscal.empty.text')}</p>
                {!canCreate && <p>{t('fiscal.empty.adminOnly')}</p>}
              </div>
            );
          }
          const current = fiscalYearContaining(years, today);
          // Un enlace desde el panel de cierre muestra primero el ejercicio seleccionado.
          const selected = params.get('year');
          const ordered = [...years].sort(
            (a, b) =>
              Number(b.id === selected) - Number(a.id === selected) ||
              b.startDate.localeCompare(a.startDate),
          );
          return (
            <>
              <p className={styles.note}>{t('fiscal.readOnly')}</p>
              {ordered.map((year) => (
                <FiscalYearSection key={year.id} year={year} current={year.id === current?.id} />
              ))}
              <p className={styles.note}>{t('fiscal.deadlineNote')}</p>
            </>
          );
        }}
      </QueryBoundary>
      {creating && query.data !== undefined && (
        <CreateFiscalYearDialog
          companyId={company.id}
          years={query.data}
          onClose={() => setCreating(false)}
          onCreated={(year) => {
            setCreating(false);
            setMessage(
              t('fiscal.form.done', {
                start: format.date(year.startDate),
                end: format.date(year.endDate),
              }),
            );
          }}
        />
      )}
    </section>
  );
}
