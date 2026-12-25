# Subdominio por empresa: servidor web, certificado y HSTS

**Guía de nginx de referencia del proyecto.** Aquí está la configuración completa del
servidor web: el frontend, el proxy a la API, el dominio raíz y el bloque por defecto.
`backend/README.md` remite a esta guía para nginx. En esa guía están las variables de
Django (`TENANT_BASE_DOMAIN`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_NUM_PROXIES`, cookie
`__Host-`, `AUTH_TRUSTED_ORIGINS`), que aquí no se repiten. Las cabeceras de seguridad del
frontend se explican en [`security-headers.md`](security-headers.md).

Todavía no hay despliegue. Este documento deja preparado el subdominio por cliente (D-111)
y la página «Tu empresa» del dominio raíz (D-115).

**Dominio: POR VERIFICAR (D-097).** `ohadaerp.com` es provisional en todos los ejemplos.
El frontend lo recibe en la compilación con `VITE_TENANT_BASE_DOMAIN` y debe coincidir
con `TENANT_BASE_DOMAIN` del backend.

## Qué sirve cada host

| Host                                | Qué sirve                                                                 |
| ----------------------------------- | ------------------------------------------------------------------------- |
| `<subdominio>.ohadaerp.com`         | La aplicación (`dist/`) y la API (`/api/` → Django). Una empresa por host |
| `ohadaerp.com`                      | Solo la página «Tu empresa» (`dist/`, sin `/api/`)                        |
| Host del admin de Django            | Host dedicado, fuera del dominio de clientes, restringido por red         |
| Cualquier otro (IP, Host inventado) | Nada: el bloque por defecto corta la conexión                             |

El mismo `dist/` sirve el dominio raíz y los subdominios. Al arrancar, el código lee
`window.location.hostname`. Si no es `<subdominio>.<VITE_TENANT_BASE_DOMAIN>` con un
subdominio válido y no reservado, muestra «Tu empresa»: no hace ninguna petición a la API
ni ofrece inicio de sesión. Los nombres reservados (`www`, `api`, `admin`…) también acaban
ahí.

### El dominio de clientes solo sirve código propio

`ohadaerp.com` y todos sus subdominios sirven **solo** esta aplicación: el frontend de
`dist/`, la API de Django y la página «Tu empresa». Todo lo demás va en **otro dominio
registrable**, nunca en un subdominio de `ohadaerp.com`:

- la web comercial;
- la página de estado;
- el correo web;
- el blog;
- cualquier servicio de un tercero.

El motivo: todos los subdominios del mismo dominio registrable son «el mismo sitio» para
el navegador. Un subdominio con código ajeno podría:

- plantar cookies que llegarían a las empresas (`SameSite` no lo impide);
- enviar peticiones «del mismo sitio» a la API.

Además, si algún día se activa HSTS con `includeSubDomains` en el raíz, obligaría a usar
HTTPS en todo `*.ohadaerp.com`. Por eso las direcciones de servicio están reservadas en
`backend/apps/core/subdomains.py` y no pueden ser de ninguna empresa.

## Compilación

```sh
VITE_TENANT_BASE_DOMAIN=ohadaerp.com npm run build
```

El build de producción **falla** si falta la variable: con `localhost`, los usuarios
acabarían en una dirección que no existe. También falla si el valor no es un dominio
válido en minúsculas. En desarrollo (`npm run dev`) el valor por defecto es `localhost`.
Si allí se usa un dominio que no es `localhost`, `*.localhost` ni `*.test`, Vite muestra
un aviso destacado.

## nginx

```nginx
# Servidor por defecto (IPv4 e IPv6): cualquier Host que no sea el nuestro se corta.
# ssl_reject_handshake corta el TLS sin presentar certificado; return 444 cierra la
# conexión sin respuesta si aun así llegase una petición.
server {
    listen 443 ssl default_server;
    listen [::]:443 ssl default_server;
    ssl_reject_handshake on;
    return 444;
}
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    return 444;
}

# Puerto 80: solo redirige a HTTPS los hosts propios.
server {
    listen 80;
    listen [::]:80;
    server_name ohadaerp.com ~^[a-z0-9-]+\.ohadaerp\.com$;
    return 301 https://$host$request_uri;
}

# Empresas: un subdominio (una sola etiqueta) por cliente.
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name ~^(?<sub>[a-z0-9-]+)\.ohadaerp\.com$;
    ssl_certificate     /etc/letsencrypt/live/ohadaerp.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ohadaerp.com/privkey.pem;
    root /srv/ohadaerp/frontend/dist;
    client_max_body_size 1m;   # = API_MAX_BODY_BYTES del backend

    location /api/ {
        # Solo la subida de archivos (justificantes de compra y documentos de empleados)
        # admite 10 MiB más la envoltura multipart.
        location ~ ^/api/(invoicing/purchase-invoices/[1-9][0-9]*/attachments|payroll/employees/[1-9][0-9]*/documents)/$ {
            client_max_body_size 11m;
            proxy_pass http://127.0.0.1:8000;
        }
        proxy_pass http://127.0.0.1:8000;   # gunicorn solo en localhost
        # De él sale la empresa y el origen propio con el que Django compara `Origin` en
        # login, refresh y logout. Nunca un valor fijo.
        proxy_set_header Host $host;
        # Se SOBRESCRIBEN siempre (nunca se encadena lo que manda el cliente). Con nginx
        # como único proxy, DJANGO_NUM_PROXIES=1 (backend/README.md).
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    location /assets/ {
        include snippets/ohadaerp-security-headers.conf;
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        try_files $uri =404;
    }
    location / {
        include snippets/ohadaerp-security-headers.conf;
        add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;
        add_header Cache-Control "no-cache" always;
        try_files $uri /index.html;   # rutas del SPA
    }
}

# Dominio raíz: solo la página «Tu empresa». Sin /api/ (no hay empresa que resolver).
server {
    listen 443 ssl;
    listen [::]:443 ssl;
    server_name ohadaerp.com;
    ssl_certificate     /etc/letsencrypt/live/ohadaerp.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/ohadaerp.com/privkey.pem;
    root /srv/ohadaerp/frontend/dist;

    location /api/ {
        return 404;
    }
    location /assets/ {
        include snippets/ohadaerp-security-headers.conf;
        add_header Strict-Transport-Security "max-age=31536000" always;   # SIN includeSubDomains
        add_header Cache-Control "public, max-age=31536000, immutable" always;
        try_files $uri =404;
    }
    location / {
        include snippets/ohadaerp-security-headers.conf;
        add_header Strict-Transport-Security "max-age=31536000" always;   # SIN includeSubDomains
        add_header Cache-Control "no-cache" always;
        try_files $uri /index.html;
    }
}
```

El snippet `snippets/ohadaerp-security-headers.conf` (CSP, `Referrer-Policy`, etc., sin
HSTS) está en [`security-headers.md`](security-headers.md).

Notas:

- **Django nunca accesible sin pasar por nginx.** Debe escuchar solo en `127.0.0.1`, en un
  socket Unix o en una red privada con cortafuegos. Quien llegue directo a gunicorn puede
  falsear `X-Forwarded-For` y `X-Forwarded-Proto`.
- **`proxy_set_header Host $host`.** La empresa activa sale del Host. Un proxy que lo
  reescriba (con un valor fijo, o con `proxy_pass` a otro nombre y `Host $proxy_host`)
  mezclaría empresas o las rompería todas. `$host` es seguro aquí porque el `server_name`
  restringido y el bloque por defecto ya han filtrado el Host. No usar `$http_host`.
- **La regex solo admite una etiqueta.** `a.b.ohadaerp.com` no casa y cae en el bloque por
  defecto. La regex es más permisiva que la regla del subdominio (longitud, guiones,
  reservados); esa regla la aplican Django (401 sin empresa) y el frontend («Tu empresa»).
- **El HSTS va en cada `location`, no en el `server`.** Un `add_header` dentro de un
  `location` anula todos los del `server`. Por eso el snippet común no lleva HSTS: cambia
  según el host.
- **`/api/` no lleva las cabeceras del snippet**: las de la API las pone Django.
- **No reescribir rutas ni cookies.** La cookie del refresh (`__Host-…`, `Path=/`) debe
  llegar tal cual.
- **El dominio raíz no pasa nada a Django.**

## Certificado

Un certificado con dos nombres:

- `*.ohadaerp.com`, para todos los subdominios de empresa;
- `ohadaerp.com`, porque el comodín no cubre el dominio raíz.

Let's Encrypt solo emite comodines con el desafío **DNS-01**. Hace falta que el proveedor
de DNS tenga API y un plugin de certbot (o un cliente ACME equivalente), con credenciales
limitadas a crear registros `_acme-challenge`. Ejemplo con el plugin genérico; el nombre
del plugin depende del proveedor y está POR VERIFICAR cuando se elija:

```sh
certbot certonly --dns-<proveedor> --dns-<proveedor>-credentials /etc/letsencrypt/<proveedor>.ini \
  -d 'ohadaerp.com' -d '*.ohadaerp.com'
```

- **Credenciales.** La renovación automática necesita esas mismas credenciales: guardarlas
  con permisos `600` y solo para root.
- **DNS.** Un registro comodín `*.ohadaerp.com` (A/AAAA) y otro para `ohadaerp.com`. Así
  una empresa nueva no necesita tocar el DNS ni el certificado.
- **Alcance del comodín.** No cubre `a.b.ohadaerp.com`, lo que es coherente con la regla de
  una sola etiqueta.

## HSTS

- **Subdominios de empresa:** `max-age=31536000; includeSubDomains`, igual que Django. En
  un host de empresa, `includeSubDomains` solo afecta a sus propios subdominios (que no
  existen), así que no tiene efecto práctico sobre otros hosts.
- **Dominio raíz: sin `includeSubDomains` hasta decidirlo.** Hay tres motivos:
  - En el raíz, ese parámetro obliga a usar HTTPS durante un año en **todo**
    `*.ohadaerp.com`, también en subdominios que todavía no existen.
  - Es difícil de revertir: los navegadores que ya lo vieron lo recuerdan hasta que caduca.
  - El dominio definitivo está POR VERIFICAR (D-097).

  Hoy cada subdominio de empresa ya envía su propio HSTS. Lo único que se pierde es la
  protección del primer acceso a un subdominio nunca visitado.

- **`preload`: no, en ningún host, hasta decidirlo.** Ni nginx ni Django lo envían:
  `SECURE_HSTS_PRELOAD` es `False` en `config/settings/prod.py`. Para inscribir el dominio
  en la lista de los navegadores, el raíz tendría que enviar `includeSubDomains; preload`.
  Se decidirá junto con `includeSubDomains` en el raíz, con el dominio definitivo.

## Admin de Django

El admin va en un host dedicado, restringido por red (VPN o lista de IP en nginx:
`allow …; deny all;`):

- Nunca en un subdominio de cliente ni en el dominio raíz.
- Preferiblemente fuera de `ohadaerp.com` (por ejemplo, en un dominio interno), para que no
  le afecte ninguna regla del dominio de clientes (HSTS, comodín, cookies del mismo sitio).

Con `DJANGO_ADMIN_ENABLED=false` (el valor por defecto), la ruta `/admin/` no existe. El
detalle de cookies y orígenes está en `backend/README.md`.

## Comprobaciones tras desplegar

- `https://empresa-demo.ohadaerp.com/` muestra el inicio de sesión.
- `https://ohadaerp.com/` muestra «Tu empresa», sin peticiones a `/api/` en la pestaña de
  red.
- `curl -vk https://<ip del servidor>/` (un Host que no es nuestro) corta el handshake. Hay
  que comprobarlo también por IPv6.
- `curl -sI https://ohadaerp.com/ | grep -i strict` no muestra `includeSubDomains`.
- El POST de login lleva `Origin: https://<subdominio>.ohadaerp.com` (no `null`).
