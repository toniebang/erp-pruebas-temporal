/**
 * Formulario de tercero: valores tal como se escriben, validación en el navegador (la
 * misma forma que exige el backend en `apps/parties/services.py`; él decide al final) y
 * paso a los datos que se envían, ya normalizados como los normaliza el servidor.
 */
import type { TFunction } from 'i18next';
import {
  type FormField,
  type Party,
  type PartyInput,
  type PartyKind,
  PARTY_KINDS,
  PAYMENT_TERM_MAX_DAYS,
} from '../api/contract';
import { charCount } from '../format/unicodeText';
import { COUNTRY_CODES, DEFAULT_COUNTRY } from './countries';

export interface PartyFormValues {
  kind: PartyKind | '';
  name: string;
  tradeName: string;
  code: string;
  taxId: string;
  country: string;
  legalForm: string;
  tradeRegisterNumber: string;
  /** Código ANIF: texto libre, sin validar el formato (POR VERIFICAR). */
  anifCode: string;
  isCustomer: boolean;
  isSupplier: boolean;
  /** Texto del campo; vacío = sin plazo. */
  paymentTermDays: string;
  city: string;
  address: string;
  email: string;
  phone: string;
  notes: string;
}

export const EMPTY_PARTY_FORM: PartyFormValues = {
  kind: '',
  name: '',
  tradeName: '',
  code: '',
  taxId: '',
  country: DEFAULT_COUNTRY,
  legalForm: '',
  tradeRegisterNumber: '',
  anifCode: '',
  isCustomer: false,
  isSupplier: false,
  paymentTermDays: '',
  city: '',
  address: '',
  email: '',
  phone: '',
  notes: '',
};

/**
 * Longitudes máximas del modelo (`Party`), contadas tras quitar los espacios sobrantes
 * y en caracteres como Python (`charCount`), no en unidades UTF-16.
 */
export const PARTY_MAX_LENGTHS = {
  code: 20,
  name: 200,
  tradeName: 200,
  taxId: 50,
  legalForm: 100,
  tradeRegisterNumber: 50,
  anifCode: 50,
  city: 100,
  address: 255,
  email: 254,
  phone: 30,
  notes: 500,
} as const;

type TextField = keyof typeof PARTY_MAX_LENGTHS;

export type PartyFormErrors = Partial<Record<FormField, string>>;

/** models.PARTY_CODE_REGEX (tras pasar a mayúsculas). */
const CODE_REGEX = /^[A-Z0-9][A-Z0-9._/-]{0,19}$/;
/** models.TAX_ID_REGEX: ASCII visible, sin espacios. */
const TAX_ID_REGEX = /^[!-~]+$/;
/** Forma mínima de un email; el servidor aplica la validación completa. */
const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
// eslint-disable-next-line no-control-regex -- solo se comprueba que sea ASCII
const ASCII = /^[\x00-\x7f]*$/;

export function partyToFormValues(party: Party): PartyFormValues {
  return {
    kind: party.kind,
    name: party.name,
    tradeName: party.tradeName,
    code: party.code,
    taxId: party.taxId,
    country: party.country,
    legalForm: party.legalForm,
    tradeRegisterNumber: party.tradeRegisterNumber,
    anifCode: party.anifCode,
    isCustomer: party.isCustomer,
    isSupplier: party.isSupplier,
    paymentTermDays: party.paymentTermDays === null ? '' : String(party.paymentTermDays),
    city: party.city,
    address: party.contact?.address ?? '',
    email: party.contact?.email ?? '',
    phone: party.contact?.phone ?? '',
    notes: party.contact?.notes ?? '',
  };
}

/** Código en mayúsculas, como lo guarda el servidor (solo si es ASCII). */
export function normalizeCode(value: string): string {
  const trimmed = value.trim();
  return ASCII.test(trimmed) ? trimmed.toUpperCase() : trimmed;
}

/** NIF sin espacios de ningún tipo y en mayúsculas (`services.normalize_tax_id`). */
export function normalizeTaxId(value: string): string {
  const compact = value.replace(/\s+/gu, '');
  return ASCII.test(compact) ? compact.toUpperCase() : compact;
}

function isPartyKind(value: string): value is PartyKind {
  return (PARTY_KINDS as readonly string[]).includes(value);
}

/**
 * Errores por campo. `withContact`: el formulario incluye dirección, email, teléfono y
 * notas (solo los roles que los ven).
 */
export function validatePartyForm(
  values: PartyFormValues,
  t: TFunction,
  withContact: boolean,
): PartyFormErrors {
  const errors: PartyFormErrors = {};
  const tooLong = (field: TextField) => {
    const max = PARTY_MAX_LENGTHS[field];
    if (charCount(values[field].trim()) > max)
      errors[field] = t('parties.form.errors.tooLong', { max });
  };

  if (!isPartyKind(values.kind)) errors.kind = t('parties.form.errors.kindRequired');
  if (values.name.trim() === '') errors.name = t('parties.form.errors.nameRequired');
  else tooLong('name');
  tooLong('tradeName');

  const code = normalizeCode(values.code);
  if (code !== '' && !CODE_REGEX.test(code)) errors.code = t('parties.form.errors.codeFormat');

  const taxId = normalizeTaxId(values.taxId);
  if (taxId !== '' && !TAX_ID_REGEX.test(taxId)) errors.taxId = t('parties.form.errors.taxIdAscii');
  else if (charCount(taxId) > PARTY_MAX_LENGTHS.taxId) {
    errors.taxId = t('parties.form.errors.tooLong', { max: PARTY_MAX_LENGTHS.taxId });
  }

  if (!COUNTRY_CODES.includes(values.country)) errors.country = t('parties.form.errors.country');
  tooLong('legalForm');
  tooLong('tradeRegisterNumber');
  // ANIF: solo la longitud del modelo; el formato está POR VERIFICAR.
  tooLong('anifCode');
  tooLong('city');

  const term = values.paymentTermDays.trim();
  if (term !== '' && (!/^\d{1,3}$/.test(term) || Number(term) > PAYMENT_TERM_MAX_DAYS)) {
    errors.paymentTermDays = t('parties.form.errors.paymentTerm', { max: PAYMENT_TERM_MAX_DAYS });
  }

  if (withContact) {
    tooLong('address');
    tooLong('phone');
    tooLong('notes');
    const email = values.email.trim();
    if (email !== '' && !EMAIL_REGEX.test(email)) errors.email = t('parties.form.errors.email');
    else tooLong('email');
  }
  return errors;
}

/** Datos que se envían (llamar solo con el formulario ya validado). */
export function formToInput(values: PartyFormValues, withContact: boolean): PartyInput {
  if (!isPartyKind(values.kind)) throw new Error('Formulario de tercero sin validar');
  const term = values.paymentTermDays.trim();
  return {
    kind: values.kind,
    name: values.name.trim(),
    tradeName: values.tradeName.trim(),
    code: normalizeCode(values.code),
    taxId: normalizeTaxId(values.taxId),
    country: values.country,
    legalForm: values.legalForm.trim(),
    tradeRegisterNumber: values.tradeRegisterNumber.trim(),
    anifCode: values.anifCode.trim(),
    isCustomer: values.isCustomer,
    isSupplier: values.isSupplier,
    paymentTermDays: term === '' ? null : Number(term),
    city: values.city.trim(),
    contact: withContact
      ? {
          address: values.address.trim(),
          email: values.email.trim(),
          phone: values.phone.trim(),
          notes: values.notes.trim(),
        }
      : null,
  };
}

/** Clave nueva para `Idempotency-Key` (ASCII visible, sin espacios). */
export function newIdempotencyKey(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
}
