import '@testing-library/jest-dom/vitest';
import { cleanup, configure } from '@testing-library/react';
import { afterEach } from 'vitest';
import { initI18n } from '../i18n';

initI18n('es');

// findBy/waitFor esperan hasta 5 s (1 s por defecto): con la CPU cargada (suite en
// paralelo, CI) la primera carga de una pantalla puede pasar de 1 s. No retrasa las
// pruebas que pasan: la espera termina en cuanto aparece lo buscado.
configure({ asyncUtilTimeout: 5_000 });

// jsdom no implementa del todo <dialog>: comportamiento mínimo de showModal/close.
if (typeof HTMLDialogElement !== 'undefined') {
  const proto = HTMLDialogElement.prototype;
  if (typeof proto.showModal !== 'function' || !('__patched' in proto)) {
    Object.defineProperty(proto, '__patched', { value: true });
    proto.showModal = function showModal(this: HTMLDialogElement) {
      this.setAttribute('open', '');
    };
    proto.close = function close(this: HTMLDialogElement) {
      if (!this.hasAttribute('open')) return;
      this.removeAttribute('open');
      this.dispatchEvent(new Event('close'));
    };
  }
}

afterEach(() => {
  cleanup();
  localStorage.clear();
});
