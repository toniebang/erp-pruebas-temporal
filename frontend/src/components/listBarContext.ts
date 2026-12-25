import { createContext, useContext } from 'react';

/** Dentro de la barra de una lista (D-271) los campos llevan su nombre en el propio hueco. */
export const ListBarContext = createContext(false);

export function useInListBar() {
  return useContext(ListBarContext);
}
