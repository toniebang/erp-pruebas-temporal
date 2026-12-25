import { useTranslation } from 'react-i18next';
import { ApiErrorNotice } from '../components/ApiErrorNotice';
import { Notice } from '../components/Notice';
import { userErrorMessage } from './userErrors';

/** Error de una escritura de usuarios: el texto propio del código o el aviso genérico. */
export function UserErrorNotice({ error }: { error: unknown }) {
  const { t } = useTranslation();
  const known = userErrorMessage(error, t);
  if (known !== null) return <Notice variant="error">{known.message}</Notice>;
  return <ApiErrorNotice error={error} />;
}
