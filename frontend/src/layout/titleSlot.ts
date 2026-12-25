import { createContext, useContext } from 'react';

/** Hueco de la barra superior donde las listas ponen su título (null: sin barra superior). */
export const TitleSlotContext = createContext<HTMLElement | null>(null);

export function useTitleSlot() {
  return useContext(TitleSlotContext);
}
