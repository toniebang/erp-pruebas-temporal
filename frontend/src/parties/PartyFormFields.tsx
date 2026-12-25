import { useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import { PARTY_KINDS } from '../api/contract';
import { Checkbox } from '../components/Checkbox';
import { Field } from '../components/Field';
import { SelectField } from '../components/SelectField';
import { htmlMaxLength } from '../format/unicodeText';
import { useFormat } from '../format/useFormat';
import { countryOptions } from './countries';
import { PARTY_MAX_LENGTHS, type PartyFormErrors, type PartyFormValues } from './partyForm';
import styles from './Parties.module.css';

export interface PartyFormFieldsProps {
  values: PartyFormValues;
  onChange: (values: PartyFormValues) => void;
  errors: PartyFormErrors;
  /** Dirección, email, teléfono y notas: solo para los roles que los ven (D-065). */
  withContact: boolean;
}

/** Margen sobre el máximo del modelo: el error se explica bajo el campo, no se corta. */
const EXTRA = 5;

/** Campos del alta y la edición de un tercero, agrupados como en una ficha de papel. */
export function PartyFormFields({ values, onChange, errors, withContact }: PartyFormFieldsProps) {
  const { t } = useTranslation();
  const { locale } = useFormat();
  const countries = useMemo(() => countryOptions(locale), [locale]);
  const set = <K extends keyof PartyFormValues>(key: K, value: PartyFormValues[K]) =>
    onChange({ ...values, [key]: value });
  const text = (key: keyof typeof PARTY_MAX_LENGTHS) => ({
    name: key,
    autoComplete: 'off',
    maxLength: htmlMaxLength(PARTY_MAX_LENGTHS[key], EXTRA),
    value: values[key],
    error: errors[key],
    onChange: (event: { target: { value: string } }) => set(key, event.target.value),
  });

  return (
    <>
      <fieldset className={styles.fieldset}>
        <legend>{t('parties.form.identification')}</legend>
        <SelectField
          label={t('parties.form.kind')}
          name="kind"
          value={values.kind}
          error={errors.kind}
          onChange={(event) => {
            const kind = PARTY_KINDS.find((item) => item === event.target.value) ?? '';
            set('kind', kind);
          }}
          options={[
            { value: '', label: t('parties.form.kindChoose') },
            ...PARTY_KINDS.map((kind) => ({ value: kind, label: t(`parties.kind.${kind}`) })),
          ]}
        />
        <Field
          className={styles.fullRow}
          label={t('parties.form.name')}
          hint={t('parties.form.nameHint')}
          {...text('name')}
        />
        <Field label={t('parties.form.tradeName')} {...text('tradeName')} />
        <Field label={t('parties.form.code')} hint={t('parties.form.codeHint')} {...text('code')} />
        <Field
          label={t('parties.form.taxId')}
          hint={t('parties.form.taxIdHint')}
          {...text('taxId')}
        />
        <SelectField
          label={t('parties.form.country')}
          name="country"
          value={values.country}
          error={errors.country}
          onChange={(event) => set('country', event.target.value)}
          options={countries}
        />
        <Field
          label={t('parties.form.legalForm')}
          hint={t('parties.form.legalFormHint')}
          {...text('legalForm')}
        />
        <Field
          label={t('parties.form.tradeRegisterNumber')}
          hint={t('parties.form.tradeRegisterNumberHint')}
          {...text('tradeRegisterNumber')}
        />
        <Field
          label={t('parties.form.anifCode')}
          hint={t('parties.form.anifCodeHint')}
          {...text('anifCode')}
        />
      </fieldset>

      <fieldset className={styles.fieldset}>
        <legend>{t('parties.form.relationship')}</legend>
        <div className={styles.fullRow}>
          <Checkbox
            label={t('parties.form.isCustomer')}
            checked={values.isCustomer}
            error={errors.isCustomer}
            onChange={(event) => set('isCustomer', event.target.checked)}
          />
          <Checkbox
            label={t('parties.form.isSupplier')}
            hint={t('parties.form.relationshipHint')}
            checked={values.isSupplier}
            error={errors.isSupplier}
            onChange={(event) => set('isSupplier', event.target.checked)}
          />
        </div>
        <Field
          label={t('parties.form.paymentTermDays')}
          hint={t('parties.form.paymentTermDaysHint')}
          name="paymentTermDays"
          inputMode="numeric"
          autoComplete="off"
          maxLength={10}
          value={values.paymentTermDays}
          error={errors.paymentTermDays}
          onChange={(event) => set('paymentTermDays', event.target.value)}
        />
      </fieldset>

      <fieldset className={styles.fieldset}>
        <legend>{t('parties.form.contact')}</legend>
        {withContact && (
          <Field
            className={styles.fullRow}
            label={t('parties.form.address')}
            {...text('address')}
          />
        )}
        <Field label={t('parties.form.city')} {...text('city')} />
        {withContact && (
          <>
            <Field label={t('parties.form.email')} type="email" {...text('email')} />
            <Field label={t('parties.form.phone')} type="tel" {...text('phone')} />
            <Field
              className={styles.fullRow}
              label={t('parties.form.notes')}
              hint={t('parties.form.notesHint')}
              {...text('notes')}
            />
          </>
        )}
      </fieldset>
    </>
  );
}
