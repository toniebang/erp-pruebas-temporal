# Frontend de OhadaERP

React + TypeScript (Vite). Interfaz en español, francés e inglés. Guía visual obligatoria:
[`docs/diseno.md`](../docs/diseno.md).

## Arrancar en desarrollo

Requisitos: Node 22 (≥ 22.12) y el backend Django levantado en `http://localhost:8000`
(ver `backend/`).

```sh
cd frontend
npm install
npm run dev
```

Abre **http://empresa-demo.localhost:5173**. La empresa sale del subdominio (D-111): cada
empresa tiene su dirección `<subdominio>.<dominio base>` y no hay selector de empresa.
`empresa-demo` es la empresa de demostración (debe existir en el backend con ese
subdominio). Chrome, Edge y Firefox resuelven `*.localhost` a 127.0.0.1 sin tocar el
archivo `hosts`.

http://localhost:5173 (el dominio raíz) solo muestra la página «Tu empresa», que pide la
dirección de la empresa y lleva a ella; ahí no hay inicio de sesión.

Vite reenvía `/api` al backend conservando el `Host` (mismo origen: sin CORS y con la
cookie del refresh, `SameSite=Strict`, `Path=/`). Otro backend:
`OHADAERP_BACKEND_URL=http://otro:8000 npm run dev`.

### Dominio base

`VITE_TENANT_BASE_DOMAIN` (por defecto `localhost`) es el dominio del que cuelgan los
subdominios de empresa. Debe coincidir con `TENANT_BASE_DOMAIN` del backend. Se fija al
compilar: `VITE_TENANT_BASE_DOMAIN=ohadaerp.com npm run build` (dominio POR VERIFICAR,
D-097). El build de producción falla si falta o no es un dominio válido (para compilar
en local: `VITE_TENANT_BASE_DOMAIN=localhost npm run build`). `npm run dev` avisa si no es
`localhost`, `*.localhost` ni `*.test`. Despliegue con
nginx y certificado comodín: [`deploy/subdominios.md`](deploy/subdominios.md).

## Comandos

| Comando             | Qué hace                                                                                                                                                                                                                          |
| ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `npm run dev`       | Servidor de desarrollo                                                                                                                                                                                                            |
| `npm run lint`      | ESLint (incluye: ningún texto fijo en JSX) y Prettier                                                                                                                                                                             |
| `npm run typecheck` | TypeScript estricto                                                                                                                                                                                                               |
| `npm test`          | Vitest + Testing Library                                                                                                                                                                                                          |
| `npm run build`     | Compilación de producción en `dist/` (exige `VITE_TENANT_BASE_DOMAIN`)                                                                                                                                                            |
| `npm run test:e2e`  | Playwright, en `empresa-demo.localhost:5173`. La primera vez: `npx playwright install chromium firefox`. La prueba con sesión necesita el backend (con la empresa `empresa-demo`) y `E2E_EMAIL` / `E2E_PASSWORD`; si no, se salta |

GitHub Actions ejecuta Chromium con un solo proceso y la API simulada. La prueba de inicio de sesión real se omite cuando falta el backend o las credenciales de prueba. Vitest utiliza hasta dos procesos para limitar el consumo de memoria de jsdom.

## Estructura

```
src/
  app/        arranque: servicios según el host (empresa o «Tu empresa») y rutas
  api/        cliente HTTP (JWT en memoria, refresh), contrato (/api/me/ comprueba que
              la empresa es la del subdominio) y errores;
              accounting.ts: llamadas de plan de cuentas y ejercicios;
              parties.ts: terceros, su mayor y su saldo;
              entries.ts y entryContract.ts: diarios, asientos (lista, detalle, alta,
              reversión), libro diario y centralización
  auth/       estado de la sesión (AuthProvider)
  chartOfAccounts/ pantalla «Plan de cuentas» (lista, alta, edición, activación, plantilla)
  company/    cabecera con la empresa de la sesión y su ejercicio de hoy; permisos por rol
  components/ Button, Field, SelectField, Checkbox, Notice, ApiErrorNotice, Kbd, Table,
              Tag, Dialog, PageHeader, QueryBoundary, Tabs, Pager, Combobox, PeriodFilter
  data/       caché de datos (TanStack Query): claves por empresa, consultas y escrituras
  entries/    pantallas «Asientos» (lista con fechas y orden), detalle (también en moneda
              extranjera), «Nuevo asiento» (borrador en memoria, cuadre en vivo, Ctrl S
              con confirmación) y diálogo de reversión
  fiscalYears/ pantalla «Periodos y cierres» (ejercicios y periodos, alta de ejercicio)
  format/     importes desde texto decimal (sin float), suma exacta con BigInt
              (decimalMath), importes escritos por el usuario (amountInput) y fechas
  journalReports/ pantalla «Libro diario»: libro diario general y centralización mensual
  i18n/       i18next, es.json, fr.json y en.json
  layout/     menú lateral, buscador Ctrl K, selector de idioma
  pages/      inicio de sesión, «Tu empresa» (dominio raíz), sin acceso, «Próximamente», carga
  parties/    pantalla «Terceros» (lista con búsqueda y filtros, alta) y ficha del
              tercero (datos, edición, activación, mayor y saldo)
  styles/     tokens.css (variables de la guía) y estilos globales
  tenant/     regla del subdominio (copia de backend/apps/core/subdomains.py, con prueba
              de paridad), dominio base y dirección de la empresa
```

## Reglas

- El access token vive solo en memoria; el refresh es una cookie httpOnly que el código no ve.
- Importes: llegan del servidor como texto y se formatean con `format/amount.ts`, nunca con `number`.
- Colores solo como variables de `styles/tokens.css`.
- Textos solo con `t()`; `es.json`, `fr.json` y `en.json` deben tener las mismas claves (hay prueba).
- La empresa la decide el servidor por el `Host`; el frontend nunca envía `X-Company`
  (las simulaciones de las pruebas fallan si aparece). Si /api/me/ devuelve otra empresa
  que la del subdominio, se cierra la sesión.
- Datos del servidor con TanStack Query: toda clave de empresa empieza por
  `['company', id, …]` con el id de /api/me/. Al cerrar sesión se borran todos.
- Los permisos por rol de `company/permissions.ts` copian las tablas del backend
  (`apps/accounting/permissions.py`, `apps/parties/permissions.py`) solo para ocultar
  botones: el backend manda. Hay pruebas de paridad que leen esos archivos.
- Los errores 429 son transitorios: los datos ya cargados se siguen viendo con un aviso y
  la consulta se reintenta tras el `Retry-After` (si pide más de un minuto, no se
  reintenta sola).
