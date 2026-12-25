/** Notación compacta del idioma para las marcas del eje («12 M», «1,5 k»). */
export function compactTickFormatter(locale: string): (value: number) => string {
  const format = new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 });
  return (value) => format.format(value);
}
