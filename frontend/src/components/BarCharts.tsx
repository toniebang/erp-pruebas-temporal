/**
 * Gráficos de barras sobre Recharts (D-189), con los colores del tema (variables CSS) y
 * sin estilos propios de la librería (docs/diseno.md, «Gráficos»).
 *
 * Los importes llegan como texto del servidor. `Number()` solo se usa para la ALTURA de
 * cada barra (geometría del dibujo); toda cifra que se lee (detalle al pasar el ratón,
 * tabla accesible) sale del texto original con el formateador del sistema. Las marcas del
 * eje son valores de la escala, no importes: se escriben en notación compacta.
 */
import type { ReactNode } from 'react';
import {
  Bar,
  BarChart,
  type BarShapeProps,
  CartesianGrid,
  Rectangle,
  ReferenceLine,
  Tooltip,
  type TooltipContentProps,
  XAxis,
  YAxis,
} from 'recharts';
import styles from './BarCharts.module.css';

/** Opacidad de una barra atenuada (mes futuro): sigue el color del tema, más claro. */
const MUTED_OPACITY = 0.3;

export interface BarSeries {
  key: string;
  label: string;
  /** Variable CSS del color (`var(--color-chart-revenue)`). */
  color: string;
}

export interface GroupedBarDatum {
  key: string;
  /** Etiqueta corta del eje («ene. 26»). */
  label: string;
  /** Importe de cada serie, texto decimal del servidor. */
  values: Readonly<Record<string, string>>;
  /** Barra atenuada (p. ej. un mes futuro). */
  muted?: boolean;
}

interface ChartRow {
  label: string;
  muted: boolean;
  datum: unknown;
  [series: string]: unknown;
}

/** Altura de dibujo de un importe decimal (nunca para mostrarlo ni sumarlo). */
function plotValue(amount: string): number {
  const value = Number(amount);
  return Number.isFinite(value) ? value : 0;
}

function rowOf(datum: unknown, props: TooltipContentProps): unknown {
  const first = props.payload[0];
  const row = first?.payload as ChartRow | undefined;
  return row?.datum ?? datum;
}

/** Barra con la opacidad de su fila: las atenuadas (meses futuros) van más claras. */
function mutedShape(props: BarShapeProps) {
  const row = props.payload as ChartRow | undefined;
  return (
    <Rectangle
      x={props.x}
      y={props.y}
      width={props.width}
      height={props.height}
      {...(props.fill === undefined ? {} : { fill: props.fill })}
      fillOpacity={row?.muted ? MUTED_OPACITY : 1}
    />
  );
}

function TooltipBox({ children }: { children: ReactNode }) {
  return <div className={styles.tooltip}>{children}</div>;
}

export interface GroupedBarChartProps<T extends GroupedBarDatum> {
  data: readonly T[];
  series: readonly BarSeries[];
  /** Nombre del gráfico (título del SVG). */
  title: string;
  /** Marca del eje de importes (valor de la escala). */
  formatTick: (value: number) => string;
  /** Contenido del detalle al pasar el ratón o con las flechas. */
  renderTooltip: (datum: T) => ReactNode;
  height?: number;
}

/** Barras agrupadas: una pareja (o más) por categoría, p. ej. ingresos y gastos por mes. */
export function GroupedBarChart<T extends GroupedBarDatum>({
  data,
  series,
  title,
  formatTick,
  renderTooltip,
  height = 260,
}: GroupedBarChartProps<T>) {
  const rows: ChartRow[] = data.map((datum) => ({
    label: datum.label,
    muted: datum.muted ?? false,
    datum,
    ...Object.fromEntries(series.map((s) => [s.key, plotValue(datum.values[s.key] ?? '0')])),
  }));
  return (
    <BarChart
      responsive
      data={rows}
      title={title}
      style={{ width: '100%', height }}
      margin={{ top: 8, right: 8, bottom: 0, left: 0 }}
    >
      <CartesianGrid vertical={false} strokeDasharray="3 3" />
      <XAxis dataKey="label" tickLine={false} interval="preserveStartEnd" />
      <YAxis tickFormatter={formatTick} tickLine={false} axisLine={false} width={56} />
      <ReferenceLine y={0} />
      <Tooltip
        cursor={{ fill: 'var(--color-surface-2)' }}
        isAnimationActive={false}
        content={(props: TooltipContentProps) =>
          props.active && props.payload.length > 0 ? (
            <TooltipBox>{renderTooltip(rowOf(null, props) as T)}</TooltipBox>
          ) : null
        }
      />
      {series.map((s) => (
        <Bar
          key={s.key}
          dataKey={s.key}
          name={s.label}
          fill={s.color}
          isAnimationActive={false}
          shape={mutedShape}
        />
      ))}
    </BarChart>
  );
}

export interface HorizontalBarDatum {
  key: string;
  /** Etiqueta de la barra («62 · Servicios exteriores A»). */
  label: string;
  /** Importe, texto decimal del servidor; admite negativos. */
  value: string;
}

export interface HorizontalBarChartProps<T extends HorizontalBarDatum> {
  data: readonly T[];
  color: string;
  title: string;
  formatTick: (value: number) => string;
  renderTooltip: (datum: T) => ReactNode;
  /** Ancho de las etiquetas de las barras. */
  labelWidth?: number;
}

/** Barras horizontales (p. ej. gastos por naturaleza), con línea en el cero. */
export function HorizontalBarChart<T extends HorizontalBarDatum>({
  data,
  color,
  title,
  formatTick,
  renderTooltip,
  labelWidth = 170,
}: HorizontalBarChartProps<T>) {
  const rows: ChartRow[] = data.map((datum) => ({
    label: datum.label,
    muted: false,
    datum,
    value: plotValue(datum.value),
  }));
  const height = Math.max(120, rows.length * 36 + 32);
  return (
    <BarChart
      responsive
      layout="vertical"
      data={rows}
      title={title}
      style={{ width: '100%', height }}
      margin={{ top: 0, right: 16, bottom: 0, left: 0 }}
    >
      <CartesianGrid horizontal={false} strokeDasharray="3 3" />
      <XAxis type="number" tickFormatter={formatTick} tickLine={false} />
      <YAxis
        type="category"
        dataKey="label"
        width={labelWidth}
        tickLine={false}
        axisLine={false}
        tickFormatter={(label: string) =>
          label.length > 28 ? `${label.slice(0, 27).trimEnd()}…` : label
        }
      />
      <ReferenceLine x={0} />
      <Tooltip
        cursor={{ fill: 'var(--color-surface-2)' }}
        isAnimationActive={false}
        content={(props: TooltipContentProps) =>
          props.active && props.payload.length > 0 ? (
            <TooltipBox>{renderTooltip(rowOf(null, props) as T)}</TooltipBox>
          ) : null
        }
      />
      <Bar dataKey="value" fill={color} isAnimationActive={false} barSize={18} />
    </BarChart>
  );
}
