# Cabeceras de seguridad del frontend en producción

Todavía no hay despliegue. Este documento deja preparada la política que debe servir el
servidor web (o el CDN) junto con `dist/`. Se aplica a **todas** las respuestas del
frontend (`index.html` y `/assets/*`); las respuestas de la API las pone Django.

Supuestos: el frontend y la API se sirven desde el **mismo origen** (la API en `/api/`),
igual que en desarrollo con el proxy de Vite. Con el subdominio por empresa (D-111) cada
empresa es un origen distinto (`https://<subdominio>.ohadaerp.com`) y `'self'` es siempre
el de esa empresa: la CSP no cambia ni hay que enumerar subdominios. Si la API pasa a otro
origen, hay que añadirlo a `connect-src` (y revisar CORS y la cookie del refresh).
Servidor, certificado y HSTS por host: [`subdominios.md`](subdominios.md).

El dominio raíz (`ohadaerp.com`, página «Tu empresa») lleva las mismas cabeceras salvo
HSTS. Esa página no llama a la API ni envía formularios: lleva al subdominio con
`location.assign`, una navegación que ni `connect-src` ni `form-action` restringen.

## Política

| Cabecera                       | Valor                                                |
| ------------------------------ | ---------------------------------------------------- |
| `Content-Security-Policy`      | ver abajo                                            |
| `Referrer-Policy`              | `same-origin` (no `no-referrer`: ver nota)           |
| `X-Content-Type-Options`       | `nosniff`                                            |
| `Cross-Origin-Opener-Policy`   | `same-origin`                                        |
| `Cross-Origin-Resource-Policy` | `same-origin`                                        |
| `Permissions-Policy`           | ver abajo                                            |
| `Strict-Transport-Security`    | depende del host: ver `subdominios.md`               |
| `X-Frame-Options`              | `DENY` (solo para navegadores sin `frame-ancestors`) |

Nota sobre `Referrer-Policy`: con `no-referrer`, la especificación Fetch hace que el navegador envíe `Origin: null` en los POST del mismo origen. El backend rechaza `Origin: null` en login, refresh y logout (protección CSRF), así que `no-referrer` rompería el inicio y el cierre de sesión. `same-origin` no envía el Referer a otros sitios y mantiene el `Origin` real. No relajar la comprobación de `Origin` del backend para «arreglar» esto. POR COMPROBAR con Playwright contra la configuración real de nginx: el POST de login lleva un `Origin` distinto de `null`.

CSP (una sola línea en la cabecera):

```
default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'
```

Permissions-Policy (la app no usa ninguna de estas funciones):

```
accelerometer=(), autoplay=(), camera=(), display-capture=(), encrypted-media=(), fullscreen=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), midi=(), payment=(), picture-in-picture=(), publickey-credentials-get=(), screen-wake-lock=(), serial=(), usb=(), xr-spatial-tracking=()
```

Notas:

- **Sin `'unsafe-inline'`** ni en `script-src` ni en `style-src`. El build no tiene
  scripts ni estilos en línea (`dist/index.html` solo enlaza `/assets/*.js` y
  `/assets/*.css`) y el código no usa atributos `style` ni `dangerouslySetInnerHTML`.
  Si en el futuro hace falta un estilo dinámico, se pone por CSSOM
  (`element.style.x = …`, que es lo que hace React con la prop `style`), no con
  `setAttribute('style', …)` ni HTML en texto, que la CSP bloquearía.
- **`img-src 'self'` sin `data:`**: el CSS compilado no contiene URIs `data:` y la app no
  muestra imágenes. Las fuentes (Public Sans, de `@fontsource`) se empaquetan en
  `/assets/`, por eso basta `font-src 'self'`.
- `frame-ancestors` solo funciona en cabecera, no en `<meta>`: no se puede trasladar la
  política a `index.html`.
- HSTS: en los subdominios de empresa `max-age=31536000; includeSubDomains`; en el
  dominio raíz `max-age=31536000` **sin** `includeSubDomains` hasta decidirlo (motivo en
  `subdominios.md`). `preload` no lo envía ningún host (ni nginx ni Django:
  `SECURE_HSTS_PRELOAD=False`) hasta tener dominio definitivo y decidirlo (inscribe el
  dominio en las listas de los navegadores y es difícil de revertir). Solo por HTTPS.
- Caché: `index.html` con `Cache-Control: no-cache`; `/assets/*` (nombres con hash) con
  `Cache-Control: public, max-age=31536000, immutable`.

## Cómo se comprobó (2026-12-07)

`npm run build` y `vite preview` con la CSP anterior en cabecera, más
`Content-Security-Policy-Report-Only: require-trusted-types-for 'script'; trusted-types 'none'`.
Con Playwright (Chromium) y la API simulada se recorrieron el login (incluido enviar el
formulario vacío), `/`, `/journal`, `/ledger`, `/trial-balance`, `/parties`,
`/sales-invoices`, `/periods` y el buscador Ctrl K, escuchando `securitypolicyviolation`
y la consola: **ninguna violación**, ni de la política aplicada ni del informe de Trusted
Types; las tres variantes de Public Sans cargaron. Control positivo: un
`setAttribute('style', …)` y un `insertAdjacentHTML` inyectados a mano sí dieron
violación (`style-src-attr` y `require-trusted-types-for`), así que la escucha funciona.

Hay que repetir la comprobación cuando se añadan pantallas con librerías nuevas
(gráficos, editores, PDF), que a menudo insertan estilos en línea.

## Pendiente de decidir

- Añadir `require-trusted-types-for 'script'; trusted-types 'none'` a la CSP aplicada.
  Hoy no da violaciones, pero conviene activarlo primero en modo informe con un punto de
  recogida (`report-to`) en producción.
- Punto de recogida de informes CSP (`report-to` / `Reporting-Endpoints`).

## Snippet nginx de las cabeceras

Solo el fichero de cabeceras. Los bloques `server` completos (subdominios de empresa,
dominio raíz, bloque por defecto, proxy a la API y HSTS por host) están en la guía de
referencia [`subdominios.md`](subdominios.md): no se repiten aquí para que no haya dos
versiones.

```nginx
# Ojo: un add_header dentro de un location anula TODOS los del server.
# Por eso las cabeceras van en un fichero incluido en cada location.
# /etc/nginx/snippets/ohadaerp-security-headers.conf
add_header Content-Security-Policy "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'" always;
add_header Referrer-Policy "same-origin" always;
add_header X-Content-Type-Options "nosniff" always;
add_header Cross-Origin-Opener-Policy "same-origin" always;
add_header Cross-Origin-Resource-Policy "same-origin" always;
add_header Permissions-Policy "accelerometer=(), autoplay=(), camera=(), display-capture=(), encrypted-media=(), fullscreen=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), midi=(), payment=(), picture-in-picture=(), publickey-credentials-get=(), screen-wake-lock=(), serial=(), usb=(), xr-spatial-tracking=()" always;
add_header X-Frame-Options "DENY" always;
# Strict-Transport-Security NO va aquí: distinto en el dominio raíz y en los subdominios.
# Se añade en cada location (subdominios.md).
```
