import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isRecord } from '../api/contract';
import { isApiError } from '../api/errors';
import {
  profileFields,
  saveProfile,
  type Employee,
  type EmployeeProfile,
  type ProfileField,
  type ProfileInput,
} from '../api/payroll';
import { useServices } from '../app/servicesContext';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Button } from '../components/Button';
import { Dialog, DialogActions, DialogCancel } from '../components/Dialog';
import { Field } from '../components/Field';
import { Notice } from '../components/Notice';
import { SelectField } from '../components/SelectField';
import styles from './Employees.module.css';

export type ProfileSection = 'payment' | 'identification';

const limits = {
  bank: 100,
  account_holder: 150,
  account_number: 50,
  id_document: 40,
  tax_id: 40,
  inseso_number: 40,
} as const;
const sectionFields = {
  payment: ['bank', 'account_holder', 'account_number'],
  identification: ['id_document', 'tax_id', 'inseso_number'],
} as const;

/** Edita una sección; el resto se envía como está: cada cambio guarda los datos completos. */
export function ProfileDialog({
  companyId,
  employee,
  profile,
  section,
  close,
  saved,
}: {
  companyId: string;
  employee: Employee;
  profile: EmployeeProfile;
  section: ProfileSection;
  close: () => void;
  saved: () => void;
}) {
  const { t } = useTranslation();
  const { client } = useServices();
  const cache = useQueryClient();
  const [draft, setDraft] = useState<ProfileInput>(
    () => Object.fromEntries(profileFields.map((key) => [key, profile[key]])) as ProfileInput,
  );
  const transfer = draft.payment_method === 'transfer';
  const required = (key: ProfileField) => transfer && (key === 'bank' || key === 'account_number');
  const unchanged = profileFields.every((key) => draft[key].trim() === profile[key]);
  const incomplete = profileFields.some((key) => required(key) && !draft[key].trim());
  const save = useMutation({
    mutationFn: () => {
      const input = Object.fromEntries(
        profileFields.map((key) => [key, draft[key].trim()]),
      ) as ProfileInput;
      return saveProfile(client, employee.employee_id, input, profile.version);
    },
    retry: false,
    gcTime: 0,
    onSuccess: async () => {
      await cache.invalidateQueries({ queryKey: ['payroll', companyId] });
      saved();
    },
  });
  const body = isApiError(save.error) && isRecord(save.error.body) ? save.error.body : null;
  const stale = body?.['code'] === 'version_conflict';
  const blocked = unchanged || incomplete || save.isPending || stale;
  return (
    <Dialog
      icon={section === 'payment' ? 'wallet' : 'user'}
      title={t(`payroll.profile.${section}`) + ' · ' + employee.name}
      wide
      busy={save.isPending}
      onClose={close}
    >
      <form
        className={styles.form}
        autoComplete="off"
        onSubmit={(e) => {
          e.preventDefault();
          if (!blocked) save.mutate();
        }}
      >
        {save.isError &&
          (stale ? (
            <Notice variant="warning">{t('payroll.stale')}</Notice>
          ) : (
            <ApiErrorNotice error={save.error} />
          ))}
        <fieldset className={styles.grid} disabled={save.isPending || stale}>
          {section === 'payment' && (
            <SelectField
              label={t('payroll.profile.payment_method')}
              value={draft.payment_method}
              options={[
                { value: '', label: t('payroll.profile.notSet') },
                { value: 'cash', label: t('monthlyPayroll.cash') },
                { value: 'transfer', label: t('monthlyPayroll.transfer') },
              ]}
              hint={t('payroll.profile.methodHint')}
              onChange={(e) => setDraft({ ...draft, payment_method: e.target.value })}
            />
          )}
          {sectionFields[section].map((key) => (
            <Field
              key={key}
              label={t(`payroll.profile.${key}`)}
              required={required(key)}
              maxLength={limits[key]}
              value={draft[key]}
              onChange={(e) => setDraft({ ...draft, [key]: e.target.value })}
            />
          ))}
        </fieldset>
        <DialogActions>
          <DialogCancel onClick={close} disabled={save.isPending}>
            {t('common.cancel')}
          </DialogCancel>
          <Button type="submit" variant="primary" disabled={blocked}>
            {t('payroll.save')}
          </Button>
        </DialogActions>
      </form>
    </Dialog>
  );
}
