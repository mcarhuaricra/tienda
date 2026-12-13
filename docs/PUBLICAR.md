# Cómo publicar la tienda en internet

La tienda publicada es solo la carpeta **`publicado/`**. Son archivos estáticos (HTML e imágenes), así que funciona en cualquier hosting estático, incluidos los gratuitos. No hace falta Python en el hosting.

```
publicado/
├── index.html      ← la tienda
├── img/            ← fotos de los productos (JPEG + miniaturas WebP)
├── p/              ← una página por producto (las que se comparten por WhatsApp)
├── robots.txt
├── sitemap.xml     ← aparece cuando configuras la URL pública
└── _headers        ← cabeceras de seguridad (Netlify y Cloudflare Pages las aplican solas)
```

`publicado/` se genera automáticamente desde tu copia local y **no incluye el panel de administración ni su contraseña**. Para ver la tienda exactamente como quedará publicada, abre `http://127.0.0.1:8000/publicado/`.

Las carpetas `respaldos/` y `datos/` y los archivos de la raíz (`index.html`, `servidor.py`, …) **no** se suben.

## 1. Antes de publicar (una sola vez)

1. Abre la tienda con `iniciar-tienda.bat` (se abre `http://127.0.0.1:8000/`, la copia con el panel) y entra a **Administrar Catálogo**.
2. En **Datos del negocio**, completa:
   - Nombre, WhatsApp y descripción de la tienda.
   - Razón social, RUC, dirección y **correo de atención**. Aparecen en el pie de página y en la política de privacidad, y a ese correo llegan los reclamos.
   - La **URL pública**. Si aún no la conoces, déjala vacía y vuelve a este paso cuando tengas la dirección (ver el paso 3).
3. En **Productos**, pulsa **Optimizar imágenes**. Genera miniaturas WebP livianas para que las tarjetas carguen rápido en el teléfono móvil.

## 2. Elegir dónde publicar

| Opción | Costo | Dificultad | Dirección que obtienes |
|---|---|---|---|
| **Netlify Drop** | Gratis | Muy fácil (arrastrar y soltar) | `https://nombre.netlify.app` o tu dominio |
| **Cloudflare Pages** | Gratis | Fácil | `https://nombre.pages.dev` o tu dominio |
| **GitHub Pages** | Gratis | Media (requiere Git) | `https://usuario.github.io/repo/` o tu dominio |
| Hosting con cPanel (Hostinger, etc.) | De pago | Fácil | Tu dominio `.pe` / `.com` |

### Netlify Drop (recomendado para empezar)

1. Entra a <https://app.netlify.com/drop> y crea una cuenta gratuita.
2. Arrastra la carpeta **`publicado`** completa a la página.
3. Netlify te da una dirección, por ejemplo `https://mi-tienda-123.netlify.app`. En *Site configuration → Change site name* puedes cambiarla.
4. Si quieres usar un dominio propio (`mitienda.pe`), configúralo en *Domain management*.

### Cloudflare Pages

1. En <https://dash.cloudflare.com>, ve a *Workers & Pages → Create → Pages → Upload assets*.
2. Ponle un nombre al proyecto y sube la carpeta **`publicado`**.

### Hosting con cPanel

1. Abre el *Administrador de archivos* y entra a `public_html/`.
2. Sube **el contenido** de `publicado/`: `index.html`, `img/`, `p/`, `robots.txt` y `sitemap.xml`. Sube lo que hay dentro, no la carpeta en sí.
3. cPanel no lee `_headers`. Pide a tu proveedor que active las mismas cabeceras en `.htaccess`. La tienda ya trae su política de seguridad (CSP) dentro de `index.html`, así que lo más importante queda cubierto igual.

## 3. Configurar la URL pública y volver a subir

Las vistas previas de WhatsApp y Facebook (foto, nombre y precio del producto) y el sitemap de Google necesitan la dirección definitiva:

1. En el panel, pon la dirección en **Datos del negocio → URL pública** (por ejemplo `https://mi-tienda-123.netlify.app/`) y guarda.
2. El servidor regenera `index.html`, `p/*.html` y `sitemap.xml` con esa dirección.
3. Vuelve a subir la carpeta `publicado/`. En Netlify, arrástrala de nuevo en *Deploys*.

Desde entonces, el botón **Compartir** y los mensajes de WhatsApp envían enlaces como `https://mi-tienda-123.netlify.app/p/12.html`, que muestran la foto del producto.

## 4. Cada vez que cambies el catálogo

1. Edita los productos en tu computadora, con `iniciar-tienda.bat`.
2. Vuelve a subir la carpeta `publicado/`.

> La tienda publicada **no tiene panel de administración**: los visitantes no ven el botón «Administrar Catálogo» ni la contraseña. Los cambios se hacen siempre en tu computadora (`iniciar-tienda.bat`) y luego se vuelve a subir `publicado/`.

## 5. Google y métricas (opcional)

- **Google Search Console** (<https://search.google.com/search-console>): agrega tu dirección, verifica la propiedad y envía `https://tu-direccion/sitemap.xml`.
- **Google Analytics 4**: crea una propiedad en <https://analytics.google.com>, copia el ID de medición (`G-XXXXXXXXXX`), pégalo en **Datos del negocio** y vuelve a publicar. Las métricas del panel solo cuentan las visitas a la tienda abierta en tu computadora. Las visitas reales se ven en Google Analytics.

## 6. Avisos legales (Perú)

- **Libro de Reclamaciones**: la tienda muestra el formulario, genera una constancia imprimible con código y prepara un correo al negocio con copia al consumidor. Como es una página estática, **no guarda ni numera** los reclamos en un servidor: el registro es el correo recibido. Conserva esos correos y responde en un plazo máximo de 15 días hábiles. Confirma con un especialista o con INDECOPI que este procedimiento cumple lo que exige tu caso.
- **Política de privacidad**: es una plantilla basada en la Ley N.° 29733. Revísala y adáptala a cómo tratas realmente los datos de tus clientes. Si activas Google Analytics, menciónalo en la política.

## 7. Seguridad al publicar

- **Cabeceras:** `_headers` aplica en Netlify y Cloudflare Pages:
  - Una política CSP que solo permite ejecutar el código propio de la tienda.
  - Bloqueo de la inserción de la tienda en marcos de otros sitios (protección contra *clickjacking*).
  - HTTPS obligatorio (HSTS).
  - Bloqueo de cámara y micrófono.
  - `nosniff`.
  Para comprobarlo una vez publicada, entra en <https://securityheaders.com> con tu dirección.
- **Bots y ataques de denegación de servicio (DDoS):** si usas Cloudflare (gratis), activa *Security → Bots → Bot Fight Mode*. Agrega una regla de *Rate limiting* (limitación de frecuencia) para limitar las peticiones por IP y, si solo vendes en Perú, considera un desafío para otros países.
- **Cuentas:** activa la verificación en dos pasos en el hosting, en el dominio y en el correo de reclamos.
- **Respaldos:** copia de vez en cuando la carpeta `respaldos/` a la nube o a una memoria USB.
