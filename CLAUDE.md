# CLAUDE.md

Este archivo orienta a Claude Code (claude.ai/code) al trabajar con el código de este repositorio.

## Descripción general

Catálogo digital de productos ("Mi Tienda") para una tienda en Perú. Es una página web estática de una sola página. Los visitantes pueden hacer lo siguiente:

- Ver, filtrar, ordenar y buscar productos.
- Abrir un modal de detalle con galería y zoom. Cada producto tiene su propio enlace.
- Consultar por WhatsApp un producto o una "lista de consulta" con varios.
- Compartir productos.
- Leer la política de privacidad y llenar el Libro de Reclamaciones.

Un panel de administración protegido con contraseña ("Administrar Catálogo", en el footer) permite editar el catálogo y los datos del negocio, restaurar respaldos y ver métricas.

El único backend es `servidor.py` (Python 3, solo biblioteca estándar). Guarda los cambios del panel en los archivos del proyecto y genera los archivos de publicación.

No hay proceso de compilación, gestor de paquetes, linter ni pruebas automatizadas.

Todos los textos de la interfaz, los comentarios y los identificadores están en español. El código nuevo también debe escribirse en español.

## Ejecución

Para servir el proyecto:

- Doble clic en `iniciar-tienda.bat`.
- O `python servidor.py [puerto] [--abrir]` (por defecto 8000, solo en 127.0.0.1). Con `--abrir`, también abre el navegador.

Si el puerto ya está ocupado, el servidor termina con un aviso. En Windows desactiva `SO_REUSEADDR` para poder detectarlo.

El servidor sirve dos páginas:

- **`/`**: la copia local, con el panel de administración. Es la que abre `--abrir`.
- **`/publicado/`**: la tienda exactamente como se sube al hosting, sin panel.

Usar este servidor, y no `python -m http.server`, cuando se vaya a editar el catálogo desde el panel.

La página también funciona sin servidor (archivo abierto directamente). En ese caso el panel trabaja en "modo local". Los respaldos automáticos, las métricas locales y "Optimizar imágenes" solo existen en modo proyecto.

La carpeta que se sube al hosting es `publicado/`. Ver `docs/PUBLICAR.md`.

## Dos copias de la página: `index.html` es la única fuente

- `index.html` (raíz): la copia local, con el panel. Las imágenes llevan el prefijo `publicado/`. **Es el único archivo que se edita a mano.**
- `publicado/index.html`: **generado** por `escribir_catalogo()` en `servidor.py`. Es `index.html` con estos cambios:
  - Sin las zonas marcadas `@admin-inicio` … `@admin-fin`. `quitar_admin()` borra esas líneas, marcadores incluidos, y falla si queda algún rastro del panel (`claveAdmin`, `#vista-admin`, `#dialogo-login`).
  - Con `PREFIJO_IMAGENES = ""`.
  - Con una CSP en el bloque de metadatos.
- `publicado/_headers`: generado. Contiene las cabeceras de seguridad para Netlify y Cloudflare Pages, con la misma CSP más `frame-ancestors 'none'`.

Después de cualquier cambio de diseño, CSS o lógica en `index.html`, hay que regenerar `publicado/`. Hay dos maneras:

- Con el servidor activo, guardar cualquier cosa desde el panel.
- Desde Python:
  ```python
  productos, sitio = servidor.leer_bloque()
  servidor.guardar_catalogo({"productos": productos, "sitio": sitio})
  ```

No editar `publicado/index.html`: el siguiente guardado lo sobrescribe.

### Marcadores del panel

Las partes del panel van entre líneas que contienen `@admin-inicio` y `@admin-fin`. Pueden ser comentarios HTML o JS. Hoy marcan:

- `claveAdmin` en `CONFIG`.
- `#vista-admin`.
- El botón «Administrar Catálogo» del footer.
- Los diálogos de acceso, producto y confirmación.
- Todo el JS del panel, desde la cabecera "🔐 PANEL DE ADMINISTRACIÓN" hasta `iniciarPanel()`.

Reglas:

- No escribir el texto de un marcador dentro de otro comentario.
- El código de la tienda no debe usar nada definido dentro de esas zonas. Lo que comparten la tienda y el panel va en la sección "Utilidades compartidas": `ICONOS`, `$aviso`, `$vistaTienda`, `mostrarAviso()`, `refrescarVistas()` y el cierre de `[data-cerrar]`.
- Las llamadas desde la tienda al panel se protegen con `typeof … === "function"`. Por ejemplo, `renderizarAdmin` e `iniciarPanel`.

### CSP de la tienda publicada

- `politica_seguridad()` solo permite los `<script>` en línea cuyo hash SHA-256 calcula `hashes_scripts()` (las etiquetas `<script>` sin atributos) y, si hay `ga4Id`, Google Analytics.
- Consecuencias:
  - Cualquier script nuevo en línea, `onclick="…"` u otro atributo de evento **no funcionará** en `publicado/`. Usar `addEventListener` o asignar propiedades como `img.onerror = …`.
  - Los scripts con `src` deben ser del mismo origen o agregarse a la política.
- `style-src` permite `'unsafe-inline'` e `img-src` permite `data:` y `https:`.

Al escribir archivos desde Python en Windows, usar `write_bytes` o `newline=""`. `Path.write_text` convierte los saltos de línea a CRLF.

## Bloques generados

Los dos bloques los reescribe `servidor.py`. Con el servidor activo no deben editarse a mano, porque el siguiente guardado los sobrescribe.

- **Bloque del catálogo** (`// @catalogo-inicio` … `// @catalogo-fin`, dentro del `<script>`). El JSON pasa por `json_para_script()`, que escapa `<` como `<` (y U+2028/U+2029) para que un texto como `</script>` no pueda cerrar la etiqueta. Contiene:
  - `PREFIJO_IMAGENES`.
  - `SITIO`: datos del negocio en JSON.
  - `PRODUCTOS_INICIALES`: JSON.
- **Bloque de metadatos** (`<!-- @meta-inicio (generado por servidor.py) -->` … `<!-- @meta-fin -->`, en `<head>`):
  - `<title>` y descripción.
  - Open Graph y `twitter:card`.
  - `canonical`, si hay `urlPublica`.
  - JSON-LD `Store` con un `ItemList` de `Product`.

## Guardado en el proyecto (`servidor.py`)

Endpoints:

- `GET /api/estado`: permite que la página detecte que corre con el servidor ("modo proyecto").
- `PUT /api/productos`: recibe `{productos, sitio}`. Por compatibilidad, también acepta solo la lista; en ese caso conserva el `sitio` actual. Hace lo siguiente, de forma atómica y con un candado:
  1. Valida con `normalizar_producto()` y `normalizar_sitio()`, que siguen las mismas reglas que `normalizarProducto()` y `validarSitio()` en JS.
  2. Crea un respaldo del estado anterior.
  3. Quita el prefijo `publicado/` de las rutas.
  4. Convierte cada imagen que llega como Data URL Base64 en `publicado/img/producto-<id>-<sha1[:8]>.jpg`. Ese resumen (hash) evita que el navegador muestre imágenes viejas guardadas en caché.
  5. Si el producto trae `imagenesMin` (lista alineada con `imagenes`, de Data URL WebP), guarda junto a cada imagen su miniatura `…-min.webp`.
  6. Reescribe los bloques de `index.html` y genera `publicado/index.html` y `publicado/_headers` (ver arriba).
  7. Genera los archivos de publicación.
  8. Mueve a `respaldos/img/` las imágenes generadas (`producto-<id>-<hash>[-min].ext`) que ya no use ningún producto. Nunca toca otros archivos, como `producto-N.jpg`.
  9. Devuelve `{productos, sitio}` con las rutas definitivas.
- `GET /api/respaldos` y `POST /api/respaldos/restaurar` (`{nombre}`):
  - Los respaldos están en `respaldos/catalogo-AAAAMMDD-HHMMSS-ffffff.json` y se conservan los últimos 50.
  - Restaurar pasa por `guardar_catalogo`, así que también respalda el estado actual.
  - Las imágenes archivadas vuelven a `publicado/img/`.
  - Si un respaldo antiguo no tiene `sitio`, se conservan los datos del negocio actuales.
- `POST /api/evento` (`{tipo, ids}`, con `tipo` en `vista`, `whatsapp`, `consulta` o `compartir`) y `GET /api/metricas`: contadores locales en `datos/metricas.json`.

Archivos de publicación que genera:

- `publicado/p/<id>.html`: página estática por producto, con Open Graph, JSON-LD y botones a WhatsApp y al catálogo. Es la URL que se comparte. Las vistas previas de WhatsApp y Facebook no ejecutan JS ni leen el `#hash`.
- `publicado/robots.txt`.
- `publicado/sitemap.xml`, solo si `sitio.urlPublica` está configurada.

### Seguridad del servidor local

- Escucha solo en `127.0.0.1`.
- **Protección contra DNS rebinding**: toda petición con `Host` distinto de `127.0.0.1:<puerto>` o `localhost:<puerto>` recibe 421. Las escrituras (`PUT`/`POST`) exigen además `Origin` igual a `http://` más uno de esos hosts; sin `Origin`, o con otro, reciben 403.
- **Rutas servidas**: solo `/`, `/index.html`, `/publicado/…` y `/api/…` (`ruta_publica()`). `servidor.py`, `respaldos/`, `datos/`, `docs/` y los demás archivos responden 404.
- **Imágenes**:
  - Solo se aceptan rutas `img/…`, URL `https://` o Data URL JPEG/PNG/WebP (`PATRON_IMAGEN_VALIDA`, igual que `esImagenValida()` en JS).
  - El contenido debe coincidir con la firma del formato (`FIRMAS_IMAGEN`).
  - Límites: 5 MB por imagen y 50 MB por petición.
- **Métricas**: como máximo `MAX_EVENTOS_POR_MINUTO` (120) eventos por minuto; los que pasen reciben 429.
- **Cabeceras** en todas las respuestas: `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` y `Cross-Origin-Resource-Policy: same-origin`.

`respaldos/` y `datos/` no se publican y están en `.gitignore`.

## Estructura de cada `index.html`

Todo está en un único archivo autocontenido, con `<style>` y `<script>` en línea. No hay dependencias externas; Google Analytics solo se carga si se configura un ID.

### CSS

- Dividido en secciones numeradas, de "1. variables" a "11. responsive". La sección "13. MEJORAS" contiene: insignias, oferta, orden, lista de consulta, pestañas del panel, respaldos y métricas, footer legal, reclamos e impresión de la constancia. La sección "14" contiene la portada (`.portada`), la cantidad de productos en las pestañas (`.filtro__cuenta`), las tarjetas compactas en móvil y el pie de página en columnas.
- Diseñado primero para móvil (mobile-first), con puntos de quiebre en 360, 560, 768, 900 y 1100 px. Desde 360 px la cuadrícula tiene 2 columnas; por debajo de 560 px las tarjetas ocultan la descripción.
- Los íconos son SVG en línea, no emojis. Los botones y pestañas táctiles miden al menos 44 px.
- Los colores de marca, la fuente y el radio de las esquinas son propiedades personalizadas de CSS definidas en `:root`.
- Identidad visual: azul petróleo (`--color-primario`, #0f4c5c) para la marca y los botones, y amarillo de etiqueta (`--color-etiqueta`, #ffd23f) reservado para los precios. El verde de WhatsApp solo se usa en los botones de WhatsApp.
- Los precios se muestran como una etiqueta colgante (`.etiqueta-precio`, con `clip-path` y el agujero dibujado con `radial-gradient`), en la tarjeta y en el modal. Es el único elemento llamativo de la página: no agregar otros adornos que compitan con él.
- `--fuente-letrero` (Bahnschrift, con alternativas DIN y condensadas del sistema) se usa en títulos, nombres de producto y precios. No se cargan fuentes externas.
- En móvil, el modal se muestra como una hoja que sube desde abajo; a partir de 768 px, como un cuadro de diálogo centrado.

### `CONFIG` (al inicio del `<script>`)

Contiene:

- Valores iniciales de la marca y del WhatsApp. Los valores activos vienen de `sitio`.
- La plantilla del mensaje de WhatsApp, con los marcadores `{producto}`, `{precio}` y `{enlace}`.
- Moneda (`PEN`/`USD`) y configuración regional (`locale`).
- Contraseña del panel (`claveAdmin`).
- Clave de `localStorage`.
- Tamaño y calidad de las imágenes: `imagenLadoMax` (2000 px en modo proyecto, para el zoom), `imagenLadoMaxLocal` (1200 px, para no llenar `localStorage`) e `imagenCalidad` (0,8).
- `maxImagenes` (4) y `zoom`.

### `sitio` (datos del negocio)

- Campos: `nombreMarca`, `descripcion`, `whatsapp`, `urlPublica`, `razonSocial`, `ruc`, `direccion`, `correo`, `telefono`, `ga4Id` y `moneda`.
- Se editan en la pestaña "Datos del negocio" del panel.
- En modo proyecto se guardan en `SITIO`. En modo local se guardan en `localStorage` (`catalogo_sitio_v1`).
- `aplicarSitio()` actualiza la marca, el `<title>`, la portada (nombre, descripción y enlace a WhatsApp) y el footer.
- `urlPublica` controla `enlaceProducto()`. Si está configurada, el enlace apunta a `p/<id>.html`; si no, a `#producto-<id>-slug`.

### `PRODUCTOS_INICIALES` y carga del catálogo

- `iniciar()` espera a `detectarModoProyecto()` y luego carga `sitio` y `PRODUCTOS`.
- En modo proyecto usa siempre el contenido del archivo. En modo local da prioridad a `localStorage`.
- "Restaurar datos iniciales" está oculto en modo proyecto.
- Si la URL trae `#producto-<id>`, al cargar se abre ese producto.

Campos de cada producto:

| Campo | Contenido |
| --- | --- |
| `id` | Número único. |
| `nombre` | Nombre del producto. |
| `categoria` | Categoría. |
| `precio` | Número. |
| `precioAnterior` | Número o `null`. Solo vale si es mayor que `precio`, y entonces se muestra tachado con el % de descuento. |
| `estado` | `"disponible"` o `"agotado"`. |
| `nuevo` | Booleano. |
| `descripcion` | Texto de la tarjeta. |
| `detalle` | Texto del modal. |
| `specs` | Objeto de pares clave/valor. |
| `imagenes` | Lista de hasta 4 rutas o URL. La primera es la principal. |

`normalizarProducto()`, en JS y en Python, sigue aceptando el formato antiguo con un único campo `imagen`.

Las pestañas de categoría se generan a partir de los valores únicos de `categoria`, en el orden en que aparecen por primera vez. El orden del arreglo es el orden "Destacados", que se cambia desde el panel.

### Lógica de la tienda

Está debajo del comentario "Normalmente NO necesitas modificar".

- El objeto `estado` (`categoria`, `busqueda`, `orden`) controla el renderizado completo con `renderizarFiltros()` y `renderizarProductos()`, que construyen cadenas de HTML.
- `ORDENES` define el orden de los productos. Los agotados van siempre al final.
- Los eventos usan delegación sobre `#filtros` y `#grid-productos`. En la cuadrícula, `[data-consulta]` agrega a la lista y `[data-id]` abre el modal.
- La búsqueda ignora las tildes gracias a `normalizar()`.

### Imágenes livianas

- Las tarjetas y la lista del panel usan `atributosMiniatura()`. Si la imagen es generada (`PATRON_IMG_GENERADA`), pide primero `…-min.webp`.
- Si la miniatura falla, `usarImagenRespaldo` pasa a `data-original` y después al SVG de `data-respaldo`.
- El modal muestra primero la versión liviana y precarga el JPEG de alta resolución; lo cambia al terminar de cargar (`mostrarImagen`). Las miniaturas del modal también usan la versión liviana.
- Open Graph usa siempre el JPEG.

### Modal, enlaces y foco

- `abrirModal(id)` hace `history.pushState` con `#producto-<id>-slug`, y `popstate` cierra o abre el modal.
- Mientras el modal está abierto, el fondo (`ZONAS_FONDO`) queda con `inert`, lo que atrapa el foco.
- Al abrir el modal se registra la métrica `vista`.

### Galería del modal

Está en la sección "Galería de ángulos + zoom".

- Distribución estilo tienda grande: desde 900 px, columna de miniaturas a la izquierda y la imagen grande a la derecha (`.modal__galeria` en cuadrícula `76px 1fr`, modal de 1120 px). En móvil, las miniaturas forman una fila desplazable debajo de la imagen.
- Las miniaturas se muestran siempre, aunque haya un solo ángulo, y usan `atributosMiniatura()`. Las flechas solo aparecen con 2 o más imágenes.
- Para cambiar de ángulo: pasar el mouse sobre una miniatura (`pointerover`), hacer clic, usar las flechas o las teclas ← →.
- Si el producto no tiene `specs`, se ocultan el título «Especificaciones» y la tabla.
- El zoom aplica `transform: scale(CONFIG.zoom)` con `transform-origin` en el punto del cursor. Con mouse se activa en `pointermove`; en pantallas táctiles, un toque lo activa o desactiva.
- Las columnas de las cuadrículas con imágenes usan `minmax(0, 1fr)`, para que las imágenes grandes no ensanchen el modal.

### Módulos de la tienda

Están antes del panel.

- **Lista de consulta**: se guarda en `localStorage` (`catalogo_consulta_v1`). La abre el botón flotante `#abrir-consulta`. `mensajeConsulta()` arma un solo WhatsApp con cantidades y total.
- **Compartir** (`compartirProducto`): usa `navigator.share`; si no está disponible, copia al portapapeles.
- **Métricas** (`registrarEvento`):
  - En modo proyecto, `fetch` con `keepalive` a `/api/evento`.
  - Si hay `ga4Id`, también `gtag`.
  - No se registra nada en modo admin.
- **Política de privacidad** (`textoPrivacidad()`): plantilla basada en la Ley N.° 29733.
- **Libro de Reclamaciones** (`#dialogo-reclamos`):
  - Genera un código `R-AAAAMMDD-HHMMSS-XXX` y una constancia imprimible.
  - Ofrece un `mailto:` a `sitio.correo` con copia al consumidor.
  - Al ser una página estática, no numera correlativamente ni archiva los reclamos.

### Persistencia

- Toda escritura pasa por `await persistir(nuevaLista, nuevoSitio = sitio)`.
- Según el modo, llama a:
  - `guardarEnProyecto()`: hace `PUT` y luego `aplicarRespuestaServidor()` aplica las rutas devueltas, con `conPrefijo()`.
  - `guardarEnNavegador()`: descarta `imagenesMin`.
- Después llama a `refrescarVistas()`.
- Devuelve `null` si todo salió bien o un mensaje de error para mostrar en el panel.
- Todo dato externo (localStorage, formulario o JSON importado) pasa por `normalizarProducto()` y `asegurarIds()`. Los datos del negocio pasan por `validarSitio()`.

### Panel de administración

Está en la sección "🔐 PANEL DE ADMINISTRACIÓN" del script.

- Alterna entre `#vista-tienda` y `#vista-admin` con el atributo `hidden` y la clase `body.modo-admin`.
- Tiene pestañas WAI-ARIA (`activarPestana`, con flechas, Inicio y Fin):
  - **Productos**:
    - Lista con ▲▼ y arrastrar y soltar (`moverProducto`). El guardado se agrupa con un retardo de 700 ms.
    - Exportar e importar JSON con `{productos, sitio}`. También acepta una lista sola.
    - "Optimizar imágenes" (`optimizarImagenes`, solo en modo proyecto): genera las miniaturas WebP que falten. Si la imagen ya cumple el tamaño máximo, reenvía los bytes originales, así no se recomprime.
  - **Datos del negocio** (`#form-negocio`).
  - **Respaldos**.
  - **Métricas**.
- El formulario de producto:
  - Tiene precio anterior, estado y "Nuevo".
  - Tiene 4 espacios de imagen (`crearSlotsImagen`). En cada uno se puede pegar una URL o subir archivos; si se eligen varios a la vez, se reparten en los espacios siguientes.
  - `redimensionarImagen()` devuelve `{imagen, miniatura}`: JPEG de `ladoMaxImagen()` y WebP de `LADO_MINIATURA` (800 px), si `soportaWebp`. Las miniaturas se envían como `imagenesMin`.
  - Las especificaciones se escriben como texto «Clave: valor, Clave: valor». `textoASpecs()` une al valor anterior cualquier fragmento sin `:`, para que valores con comas como "USB-C, carga rápida" sobrevivan a la edición.
- Usa elementos `<dialog>` nativos para el acceso, el formulario y las confirmaciones (`confirmar()` devuelve una Promesa).
- La sesión se recuerda en `sessionStorage`.

## Convenciones que deben mantenerse

- Los datos de los productos y del negocio se insertan en cadenas de HTML, así que cada valor debe pasar por `escaparHTML()` antes de interpolarse. En el modal, usar `textContent` cuando sea posible. En Python, las páginas generadas usan `html.escape`.
- Si una imagen no carga o falta, se reemplaza por un SVG en línea generado por `imagenRespaldo`. La cuadrícula y la lista del panel comparten el listener `usarImagenRespaldo`, registrado en fase de captura, y la imagen del modal usa `onerror`.
- La contraseña del panel se valida en el navegador y solo existe en la copia local. `publicado/` no incluye el panel. Solo evita ediciones accidentales, no ofrece seguridad real.
- Las URL de imagen siempre pasan por `esImagenValida()` en JS y por `PATRON_IMAGEN_VALIDA` en Python.
- Deben conservarse las funciones de accesibilidad existentes:
  - `aria-pressed` en las pestañas de filtro y en los botones de consulta.
  - Contador de resultados con `aria-live`.
  - Cuadro de diálogo con `aria-modal` y fondo `inert`.
  - Devolución del foco al último elemento al cerrar el modal.
  - Cierre con la tecla Escape.
  - Pestañas del panel con roles ARIA.
  - Soporte de `prefers-reduced-motion`.
- El nombre "Mi Tienda" está escrito en `<title>` y en `#nombre-marca` como valor inicial. `aplicarSitio()` lo reemplaza con `sitio.nombreMarca`.
- Los textos legales (privacidad y reclamos) son plantillas. Cualquier cambio debe advertir que conviene validarlos con un especialista.
