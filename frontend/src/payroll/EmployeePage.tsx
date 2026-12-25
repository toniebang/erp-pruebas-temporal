import { useQuery, useQueryClient } from '@tanstack/react-query';
import { type ReactNode, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useParams } from 'react-router';
import { ApiError } from '../api/errors';
import {
  documentKinds,
  downloadDocument,
  employeeRecord,
  isEmployeeId,
  MAX_DOCUMENTS,
  positionLabel,
  removeDocument,
  uploadDocument,
  type EmployeeRecord,
} from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { useCompany } from '../company/useCompany';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Attachments } from '../components/Attachments';
import { Button } from '../components/Button';
import { Icon } from '../components/Icon';
import { IconButton } from '../components/IconButton';
import { Notice } from '../components/Notice';
import { PageHeader } from '../components/PageHeader';
import { QueryBoundary } from '../components/QueryBoundary';
import { useFormat } from '../format/useFormat';
import { ContractBadge, ContractDialog } from './ContractDialog';
import { EmployeeDialog } from './EmployeeDialog';
import { HistoryList } from './EmployeeHistory';
import styles from './EmployeePage.module.css';
import { EMPLOYEES_PATH } from './links';
import { ProfileDialog, type ProfileSection } from './ProfileDialog';
import { useVacationBalance } from './useVacationBalance';
import { VacationDialog } from './VacationDialog';

/** Ficha del empleado en su propia página (D-281). */
export function EmployeePage() {
  const { t } = useTranslation();
  const company = useCompany();
  const { employeeId = '' } = useParams();
  return (
    <section className={styles.page}>
      <Link to={EMPLOYEES_PATH} className={styles.back}>
        <Icon name="chevronLeft" size={16} /> {t('payroll.record.back')}
      </Link>
      {isEmployeeId(employeeId) ? (
        <EmployeeDetail
          key={`${company.id}-${employeeId}`}
          companyId={company.id}
          id={employeeId}
        />
      ) : (
        <>
          <PageHeader title={t('payroll.detail')} />
          <ApiErrorNotice
            error={new ApiError('notFound', { status: 404 })}
            title={t('payroll.record.error')}
          />
        </>
      )}
    </section>
  );
}

type OpenDialog = 'conditions' | 'contract' | 'vacations' | ProfileSection | null;

function EmployeeDetail({ companyId, id }: { companyId: string; id: string }) {
  const { t, i18n } = useTranslation();
  const { client } = useServices();
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const [message, setMessage] = useState<string | null>(null);
  const query = useQuery({
    queryKey: ['payroll', companyId, 'employee', id],
    queryFn: ({ signal }) => employeeRecord(client, id, signal),
    gcTime: 0,
  });
  const record = query.data;
  const open = (which: OpenDialog) => {
    setMessage(null);
    setDialog(which);
  };
  const close = () => setDialog(null);
  const saved = (text: string) => () => {
    setDialog(null);
    setMessage(text);
  };
  const employee = record?.employee;
  return (
    <>
      <PageHeader
        title={employee?.name ?? t('payroll.detail')}
        {...(employee
          ? { intro: `${employee.code} · ${positionLabel(employee, i18n.language)}` }
          : {})}
        actions={
          employee && (
            <>
              <Button size="header" onClick={() => open('vacations')}>
                <Icon name="calendar" size={16} /> {t('payroll.record.vacations')}
              </Button>
              <Button size="header" onClick={() => open('contract')}>
                <Icon name="signedFile" size={16} /> {t('payroll.contract.title')}
              </Button>
            </>
          )
        }
      />
      {message && <Notice variant="success">{message}</Notice>}
      <QueryBoundary
        query={query}
        loadingText={t('payroll.record.loading')}
        errorTitle={t('payroll.record.error')}
      >
        {(data) => <Sections companyId={companyId} record={data} open={open} />}
      </QueryBoundary>
      {employee && dialog === 'conditions' && (
        <EmployeeDialog
          companyId={companyId}
          employee={employee}
          close={close}
          saved={saved(t('payroll.saved'))}
        />
      )}
      {employee && dialog === 'contract' && (
        <ContractDialog
          companyId={companyId}
          employee={employee}
          close={close}
          saved={saved(t('payroll.contract.saved'))}
        />
      )}
      {employee && dialog === 'vacations' && (
        <VacationDialog company={companyId} employee={employee} close={close} />
      )}
      {record && (dialog === 'payment' || dialog === 'identification') && (
        <ProfileDialog
          companyId={companyId}
          employee={record.employee}
          profile={record.profile}
          section={dialog}
          close={close}
          saved={saved(t('payroll.profile.saved'))}
        />
      )}
    </>
  );
}

function Card({
  title,
  badge,
  edit,
  children,
}: {
  title: string;
  badge?: ReactNode;
  edit?: { label: string; onClick: () => void };
  children: ReactNode;
}) {
  const titleId = useId();
  return (
    <section className={styles.card} aria-labelledby={titleId}>
      <div className={styles.heading}>
        <h2 id={titleId}>{title}</h2>
        {badge}
        {edit && (
          <IconButton
            icon="edit"
            className={styles.edit}
            label={edit.label}
            onClick={edit.onClick}
          />
        )}
      </div>
      {children}
    </section>
  );
}

function Item({ label, value, code }: { label: string; value: string; code?: boolean }) {
  const { t } = useTranslation();
  return (
    <div>
      <dt>{label}</dt>
      <dd className={value ? (code ? 'num' : undefined) : styles.notSet}>
        {value || t('payroll.profile.notSet')}
      </dd>
    </div>
  );
}

function Sections({
  companyId,
  record,
  open,
}: {
  companyId: string;
  record: EmployeeRecord;
  open: (which: OpenDialog) => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const cache = useQueryClient();
  const format = useFormat();
  const { employee, profile, documents } = record;
  const id = employee.employee_id;
  const vacations = useVacationBalance(companyId, id, 1);
  const queryKey = ['payroll', companyId, 'employee', id];
  const updated = profile.updated && (
    <p className={styles.note}>
      {t('payroll.profile.updated', {
        author: profile.updated.author,
        date: format.dateTime(profile.updated.at),
      })}
    </p>
  );
  return (
    <>
      <Card
        title={t('payroll.record.conditions')}
        badge={<ContractBadge employee={employee} />}
        edit={{ label: t('payroll.edit'), onClick: () => open('conditions') }}
      >
        <dl className={styles.list}>
          <Item
            label={t('payroll.record.salary')}
            value={format.amount(employee.base_salary, { currency: 'XAF', withCurrencyCode: true })}
            code
          />
          <Item label={t('payroll.department')} value={employee.department} />
          <Item label={t('payroll.schedule')} value={t(`payroll.${employee.schedule}`)} />
          <Item label={t('payroll.date')} value={format.date(employee.effective_from)} />
          <Item
            label={t('payroll.contract.start')}
            value={employee.contract_start ? format.date(employee.contract_start) : ''}
          />
          {employee.contract_start && (
            <Item
              label={t(employee.contract_end ? 'payroll.contract.end' : 'payroll.contract.type')}
              value={
                employee.contract_end
                  ? format.date(employee.contract_end)
                  : t('payroll.contract.permanent')
              }
            />
          )}
          {employee.inactive_from && (
            <>
              <Item
                label={t('payroll.contract.inactive')}
                value={format.date(employee.inactive_from)}
              />
              <Item label={t('payroll.contract.reason')} value={employee.exit_reason} />
            </>
          )}
          {vacations.data && (
            <Item
              label={t('payroll.record.vacations')}
              value={t('payroll.record.days', { count: vacations.data.balance })}
            />
          )}
        </dl>
      </Card>
      <div className={styles.columns}>
        <Card
          title={t('payroll.profile.payment')}
          edit={{ label: t('payroll.profile.editPayment'), onClick: () => open('payment') }}
        >
          <dl className={styles.list}>
            <Item
              label={t('payroll.profile.payment_method')}
              value={profile.payment_method && t(`monthlyPayroll.${profile.payment_method}`)}
            />
            <Item label={t('payroll.profile.bank')} value={profile.bank} />
            <Item label={t('payroll.profile.account_holder')} value={profile.account_holder} />
            <Item label={t('payroll.profile.account_number')} value={profile.account_number} code />
          </dl>
        </Card>
        <Card
          title={t('payroll.profile.identification')}
          edit={{
            label: t('payroll.profile.editIdentification'),
            onClick: () => open('identification'),
          }}
        >
          <dl className={styles.list}>
            <Item label={t('payroll.profile.id_document')} value={profile.id_document} code />
            <Item label={t('payroll.profile.tax_id')} value={profile.tax_id} code />
            <Item label={t('payroll.profile.inseso_number')} value={profile.inseso_number} code />
          </dl>
        </Card>
      </div>
      {updated}
      <Card title={t('payroll.documents.title')}>
        <Attachments
          companyId={companyId}
          files={documents}
          max={MAX_DOCUMENTS}
          uploads={documentKinds.map((kind) => ({
            label: t(`payroll.documents.add.${kind}`),
            text: t(`payroll.documents.${kind}`),
            send: (file) => uploadDocument(client, id, kind, file),
          }))}
          download={(file) => downloadDocument(client, id, file)}
          remove={(file) => removeDocument(client, id, file)}
          onChange={(update) =>
            cache.setQueryData<EmployeeRecord>(
              queryKey,
              (old) => old && { ...old, documents: update(old.documents) },
            )
          }
          refresh={() => void cache.invalidateQueries({ queryKey })}
          describe={(file) => t(`payroll.documents.${file.kind}`)}
          texts={{
            hint: t('payroll.documents.hint'),
            empty: t('payroll.documents.empty'),
            limit: t('payroll.documents.limit'),
            confirm: t('payroll.documents.confirm'),
            removed: t('payroll.documents.removed'),
          }}
        />
      </Card>
      <Card title={t('payroll.history')}>
        <HistoryList employee={employee} companyId={companyId} />
      </Card>
    </>
  );
}
