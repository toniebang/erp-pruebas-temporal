import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Button } from '../components/Button';

/** Copia `text` al portapapeles y dice si lo ha conseguido. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const { t } = useTranslation();
  const [result, setResult] = useState<'copied' | 'copyFailed' | null>(null);
  const copy = async () => {
    try {
      // Sin HTTPS el navegador no ofrece el portapapeles: también acaba en el catch.
      await navigator.clipboard.writeText(text);
      setResult('copied');
    } catch {
      setResult('copyFailed');
    }
  };
  return (
    <>
      <Button onClick={() => void copy()}>{label}</Button>
      <span role="status">{result && t(`twoFactor.${result}`)}</span>
    </>
  );
}
