import { serverMessage } from '../i18n/serverMessages';
import { Notice } from '../components/Notice';
import { SafeText } from '../components/SafeText';

/**
 * Avisos que devuelve el servidor al guardar o registrar (número del proveedor repetido,
 * base que no cuadra, fecha fuera de orden, sin IVA...). Se mantiene el mensaje original cuando no hay traducción.
 */
export function ServerWarnings({
  title,
  warnings,
}: {
  title: string;
  warnings: readonly string[];
}) {
  if (warnings.length === 0) return null;
  return (
    <Notice variant="warning">
      <p>{title}</p>
      <ul>
        {warnings.map((warning, index) => (
          <li key={`${index}-${warning}`}>
            <SafeText text={serverMessage(warning)} />
          </li>
        ))}
      </ul>
    </Notice>
  );
}
