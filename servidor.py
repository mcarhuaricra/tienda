"""
Servidor local de la tienda.

Sirve los archivos estáticos del proyecto y expone una API mínima para que el
panel "Administrar Catálogo" guarde los cambios directamente en el proyecto:

  - Las imágenes subidas (Data URL en Base64) se convierten en archivos dentro
    de publicado/img/ (más una miniatura WebP "-min" para las tarjetas).
  - El catálogo y los datos del negocio se reescriben en el bloque generado de
    publicado/index.html y de index.html.
  - Se generan los archivos para compartir y para buscadores: una página por
    producto (publicado/p/<id>.html), sitemap.xml, robots.txt y las etiquetas
    Open Graph / JSON-LD del <head>.
  - Antes de cada cambio se guarda un respaldo en respaldos/ (y las imágenes que
    dejan de usarse se mueven a respaldos/img/ en lugar de borrarse).
  - Registra métricas simples (vistas y clics de WhatsApp) en datos/metricas.json.

Uso:
    python servidor.py            # http://127.0.0.1:8000
    python servidor.py 8080       # otro puerto
    python servidor.py --abrir    # además abre la tienda en el navegador
    (o doble clic en iniciar-tienda.bat)

Solo escucha en 127.0.0.1: la API escribe archivos y no debe exponerse a la red.
Requiere únicamente la biblioteca estándar de Python 3.
"""

import base64
import binascii
import hashlib
import html
import json
import posixpath
import re
import shutil
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

RAIZ = Path(__file__).resolve().parent
PUBLICADO = RAIZ / "publicado"
CARPETA_IMG = PUBLICADO / "img"
CARPETA_PAGINAS = PUBLICADO / "p"            # una página estática por producto
RESPALDOS = RAIZ / "respaldos"
RESPALDOS_IMG = RESPALDOS / "img"
ARCHIVO_METRICAS = RAIZ / "datos" / "metricas.json"

# Cada página del catálogo y el prefijo que necesitan sus rutas de imagen
# relativas. Las rutas se guardan siempre relativas a publicado/ ("img/...").
PAGINAS = [
    (PUBLICADO / "index.html", ""),
    (RAIZ / "index.html", "publicado/"),
]

# Zonas exclusivas del panel de administración. Solo existen en la copia local
# (index.html); al generar publicado/index.html se quitan las líneas entre
# ADMIN_INICIO y ADMIN_FIN (ambas incluidas).
ADMIN_INICIO = "@admin-inicio"
ADMIN_FIN = "@admin-fin"

# Marcadores de los bloques generados dentro de cada index.html
MARCA_INICIO = "// @catalogo-inicio"
MARCA_FIN = "// @catalogo-fin"
META_INICIO = "<!-- @meta-inicio"  # seguido de " (generado por servidor.py) -->"
META_FIN = "<!-- @meta-fin -->"

TAMANO_MAX_PETICION = 50 * 1024 * 1024   # 50 MB por guardado
TAMANO_MAX_IMAGEN = 5 * 1024 * 1024      # 5 MB por imagen
TAMANO_MAX_EVENTO = 2048                 # bytes por evento de métricas
MAX_IMAGENES = 4                         # ángulos por producto (la primera es la principal)
MAX_RESPALDOS = 50                       # respaldos que se conservan
EXTENSIONES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
EVENTOS_PERMITIDOS = {"vista", "whatsapp", "consulta", "compartir"}

# Imágenes creadas por este servidor (las únicas que puede mover a respaldos)
PATRON_IMG_GENERADA = re.compile(r"^producto-\d+-[0-9a-f]{8}(-min)?\.(jpg|png|webp)$")
PATRON_DATA_URL = re.compile(r"^data:(image/[a-z+]+);base64,(.*)$", re.S)

# Rutas de imagen aceptadas: archivos del proyecto (img/...), URL https y
# archivos subidos (Data URL JPEG/PNG/WebP). Mismas reglas que esImagenValida() en JS.
PATRON_IMAGEN_VALIDA = re.compile(
    r"^(?:(?:publicado/)?img/[A-Za-z0-9_.-]+"
    r"|https://[^\s\"'<>]+"
    r"|data:image/(?:jpeg|png|webp);base64,[A-Za-z0-9+/=]+)$")

# Firma (primeros bytes) de cada formato: el contenido debe coincidir con el tipo declarado
FIRMAS_IMAGEN = {
    "image/jpeg": lambda d: d[:3] == b"\xff\xd8\xff",
    "image/png": lambda d: d[:8] == b"\x89PNG\r\n\x1a\n",
    "image/webp": lambda d: d[:4] == b"RIFF" and d[8:12] == b"WEBP",
}

# Límite de eventos de métricas (por minuto) para que nada pueda inflarlas o llenar el disco
MAX_EVENTOS_POR_MINUTO = 120
PATRON_RESPALDO = re.compile(r"^catalogo-\d{8}-\d{6}-\d{6}\.json$")

# Evitan que dos operaciones simultáneas se mezclen
candado = threading.Lock()
candado_metricas = threading.Lock()


class ErrorValidacion(Exception):
    """Error en los datos recibidos; el mensaje se muestra en el panel."""


# ---------------------------------------------------------------------------
# Validación y normalización
# ---------------------------------------------------------------------------

def texto(valor, maximo=None):
    t = str(valor if valor is not None else "").strip()
    return t[:maximo] if maximo else t


def numero(valor):
    try:
        n = round(float(valor), 2)
        return n if n >= 0 else None
    except (TypeError, ValueError):
        return None


def normalizar_producto(p):
    """Valida un producto y devuelve solo los campos conocidos."""
    if not isinstance(p, dict):
        raise ErrorValidacion("Cada producto debe ser un objeto.")

    nombre = texto(p.get("nombre"), 120)
    precio = numero(p.get("precio"))
    if not nombre or precio is None:
        raise ErrorValidacion(f"Producto inválido: «{nombre or 'sin nombre'}» necesita nombre y precio.")

    specs = p.get("specs") if isinstance(p.get("specs"), dict) else {}

    # "imagenes" es una lista (máx. 4). Se acepta también el formato anterior
    # con un único campo "imagen" (JSON exportados antes de la galería).
    fuente = p.get("imagenes") if isinstance(p.get("imagenes"), list) else [p.get("imagen")]
    imagenes = [texto(i) for i in fuente if texto(i)]
    if any(not PATRON_IMAGEN_VALIDA.match(i) for i in imagenes):
        raise ErrorValidacion(f"«{nombre}» tiene una imagen no válida: usa una URL https:// o sube un archivo.")
    if len(imagenes) > MAX_IMAGENES:
        raise ErrorValidacion(f"«{nombre}» tiene más de {MAX_IMAGENES} imágenes.")

    # Precio anterior: solo tiene sentido si es mayor que el actual (oferta)
    precio_anterior = numero(p.get("precioAnterior"))
    if precio_anterior is not None and precio_anterior <= precio:
        precio_anterior = None

    try:
        id_ = int(p.get("id"))
    except (TypeError, ValueError):
        id_ = 0

    return {
        "id": id_,
        "nombre": nombre,
        "categoria": texto(p.get("categoria"), 60) or "General",
        "precio": precio,
        "precioAnterior": precio_anterior,
        "estado": "agotado" if p.get("estado") == "agotado" else "disponible",
        "nuevo": bool(p.get("nuevo")),
        "descripcion": texto(p.get("descripcion"), 300),
        "detalle": texto(p.get("detalle"), 3000),
        "specs": {texto(k, 80): texto(v, 200) for k, v in specs.items() if texto(k)},
        "imagenes": imagenes,
    }


def asegurar_ids(lista):
    """Asigna ids enteros, positivos y únicos a los productos que no los tengan."""
    maximo = max((p["id"] for p in lista if p["id"] > 0), default=0)
    usados = set()
    for p in lista:
        if p["id"] <= 0 or p["id"] in usados:
            maximo += 1
            p["id"] = maximo
        usados.add(p["id"])
    return lista


def normalizar_sitio(s):
    """Datos del negocio editables desde el panel ("Datos del negocio")."""
    s = s if isinstance(s, dict) else {}
    sitio = {
        "nombreMarca": texto(s.get("nombreMarca"), 60) or "Mi Tienda",
        "descripcion": texto(s.get("descripcion"), 200),
        "whatsapp": re.sub(r"\D", "", texto(s.get("whatsapp"))),
        "urlPublica": texto(s.get("urlPublica"), 200),
        "razonSocial": texto(s.get("razonSocial"), 120),
        "ruc": re.sub(r"\D", "", texto(s.get("ruc"))),
        "direccion": texto(s.get("direccion"), 200),
        "correo": texto(s.get("correo"), 120),
        "telefono": texto(s.get("telefono"), 30),
        "ga4Id": texto(s.get("ga4Id"), 30).upper(),
        "moneda": "USD" if s.get("moneda") == "USD" else "PEN",
    }
    if sitio["whatsapp"] and not 8 <= len(sitio["whatsapp"]) <= 15:
        raise ErrorValidacion("El WhatsApp debe tener entre 8 y 15 dígitos, con código de país (ej. 51987654321).")
    if sitio["urlPublica"]:
        if not re.match(r"^https?://[^\s/]+", sitio["urlPublica"]):
            raise ErrorValidacion("La URL pública debe empezar por https:// (ej. https://mitienda.pe/).")
        if not sitio["urlPublica"].endswith("/"):
            sitio["urlPublica"] += "/"
    if sitio["ruc"] and len(sitio["ruc"]) != 11:
        raise ErrorValidacion("El RUC debe tener 11 dígitos.")
    if sitio["correo"] and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", sitio["correo"]):
        raise ErrorValidacion("El correo no tiene un formato válido.")
    if sitio["ga4Id"] and not re.match(r"^G-[A-Z0-9]{4,20}$", sitio["ga4Id"]):
        raise ErrorValidacion("El ID de Google Analytics debe tener el formato G-XXXXXXX.")
    return sitio


# ---------------------------------------------------------------------------
# Lectura del bloque generado actual
# ---------------------------------------------------------------------------

def leer_bloque(ruta=PUBLICADO / "index.html"):
    """Devuelve (productos, sitio) tal como están escritos en el HTML."""
    contenido = ruta.read_text(encoding="utf-8")
    decodificador = json.JSONDecoder()

    def valor(nombre, por_defecto):
        marca = f"const {nombre} = "
        pos = contenido.find(marca)
        if pos < 0:
            return por_defecto
        return decodificador.raw_decode(contenido, pos + len(marca))[0]

    return valor("PRODUCTOS_INICIALES", []), valor("SITIO", {})


# ---------------------------------------------------------------------------
# Imágenes
# ---------------------------------------------------------------------------

def ruta_canonica(imagen):
    """Convierte la ruta que envía cualquiera de las páginas a una relativa a publicado/."""
    for _, prefijo in PAGINAS:
        if prefijo and imagen.startswith(prefijo):
            return imagen[len(prefijo):]
    return imagen


def nombre_miniatura(nombre_archivo):
    """producto-12-a1b2c3d4.jpg → producto-12-a1b2c3d4-min.webp"""
    return re.sub(r"\.(jpg|png|webp)$", "-min.webp", nombre_archivo)


def decodificar_data_url(imagen, producto):
    coincidencia = PATRON_DATA_URL.match(imagen)
    if not coincidencia:
        return None, None
    tipo, datos_b64 = coincidencia.groups()
    if tipo not in EXTENSIONES:
        raise ErrorValidacion(f"Formato de imagen no admitido: {tipo}.")
    try:
        datos = base64.b64decode(datos_b64, validate=True)
    except (binascii.Error, ValueError):
        raise ErrorValidacion(f"Una imagen de «{producto['nombre']}» está dañada.")
    if len(datos) > TAMANO_MAX_IMAGEN:
        raise ErrorValidacion(f"Una imagen de «{producto['nombre']}» supera los 5 MB.")
    if not FIRMAS_IMAGEN[tipo](datos):
        raise ErrorValidacion(f"Una imagen de «{producto['nombre']}» no es un archivo {EXTENSIONES[tipo].upper()} válido.")
    return tipo, datos


def guardar_imagen(producto, imagen, miniatura=None):
    """Si la imagen es una Data URL, la guarda en publicado/img/ y devuelve su ruta.

    `miniatura` (opcional) es la Data URL WebP reducida que genera el navegador;
    se guarda junto a la imagen con el sufijo "-min.webp".
    """
    tipo, datos = decodificar_data_url(imagen, producto)
    if datos is None:
        ruta = ruta_canonica(imagen)
        recuperar_de_respaldo(ruta)
        return ruta

    # El hash en el nombre evita que el navegador muestre una versión en caché
    huella = hashlib.sha1(datos).hexdigest()[:8]
    nombre_archivo = f"producto-{producto['id']}-{huella}.{EXTENSIONES[tipo]}"
    CARPETA_IMG.mkdir(parents=True, exist_ok=True)
    destino = CARPETA_IMG / nombre_archivo
    if not destino.exists():
        destino.write_bytes(datos)

    if isinstance(miniatura, str):
        tipo_min, datos_min = decodificar_data_url(miniatura, producto)
        if tipo_min == "image/webp":
            (CARPETA_IMG / nombre_miniatura(nombre_archivo)).write_bytes(datos_min)

    return f"img/{nombre_archivo}"


def recuperar_de_respaldo(ruta):
    """Si una imagen referenciada está en respaldos/img (p. ej. al restaurar), la devuelve a su sitio."""
    if not ruta.startswith("img/"):
        return
    nombre = Path(ruta).name
    for archivo in (nombre, nombre_miniatura(nombre)):
        origen, destino = RESPALDOS_IMG / archivo, CARPETA_IMG / archivo
        if origen.exists() and not destino.exists():
            shutil.move(str(origen), str(destino))


def imagenes_en_uso(lista):
    nombres = set()
    for p in lista:
        for i in p["imagenes"]:
            if i.startswith("img/"):
                nombres.add(Path(i).name)
                nombres.add(nombre_miniatura(Path(i).name))
    return nombres


def archivar_imagenes_huerfanas(lista):
    """Mueve a respaldos/img las imágenes generadas que ya no usa ningún producto.

    No se borran: así un respaldo antiguo puede restaurarse con sus fotos.
    """
    en_uso = imagenes_en_uso(lista)
    for archivo in CARPETA_IMG.glob("producto-*"):
        if PATRON_IMG_GENERADA.match(archivo.name) and archivo.name not in en_uso:
            RESPALDOS_IMG.mkdir(parents=True, exist_ok=True)
            shutil.move(str(archivo), str(RESPALDOS_IMG / archivo.name))


# ---------------------------------------------------------------------------
# Respaldos
# ---------------------------------------------------------------------------

def crear_respaldo():
    """Guarda el catálogo actual (antes de modificarlo) en respaldos/."""
    productos, sitio = leer_bloque()
    RESPALDOS.mkdir(exist_ok=True)
    marca = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    contenido = {"fecha": datetime.now().isoformat(timespec="seconds"), "productos": productos, "sitio": sitio}
    (RESPALDOS / f"catalogo-{marca}.json").write_text(
        json.dumps(contenido, ensure_ascii=False, indent=2), encoding="utf-8")
    podar_respaldos()


def listar_respaldos():
    archivos = sorted((a for a in RESPALDOS.glob("catalogo-*.json") if PATRON_RESPALDO.match(a.name)),
                      reverse=True) if RESPALDOS.exists() else []
    resultado = []
    for archivo in archivos:
        try:
            datos = json.loads(archivo.read_text(encoding="utf-8"))
            resultado.append({"nombre": archivo.name, "fecha": datos.get("fecha", ""),
                              "productos": len(datos.get("productos", []))})
        except (OSError, json.JSONDecodeError):
            continue
    return resultado


def podar_respaldos():
    """Conserva los últimos MAX_RESPALDOS y borra las imágenes archivadas que ya nadie usa."""
    archivos = sorted(a for a in RESPALDOS.glob("catalogo-*.json") if PATRON_RESPALDO.match(a.name))
    for viejo in archivos[:-MAX_RESPALDOS]:
        viejo.unlink()
    if not RESPALDOS_IMG.exists():
        return
    usadas = set()
    for archivo in archivos[-MAX_RESPALDOS:]:
        try:
            productos = json.loads(archivo.read_text(encoding="utf-8")).get("productos", [])
            usadas |= imagenes_en_uso([normalizar_producto(p) for p in productos])
        except (OSError, json.JSONDecodeError, ErrorValidacion):
            continue
    for imagen in RESPALDOS_IMG.iterdir():
        if imagen.name not in usadas:
            imagen.unlink()


def leer_respaldo(nombre):
    if not PATRON_RESPALDO.match(nombre or "") or not (RESPALDOS / nombre).exists():
        raise ErrorValidacion("El respaldo indicado no existe.")
    datos = json.loads((RESPALDOS / nombre).read_text(encoding="utf-8"))
    resultado = {"productos": datos.get("productos", [])}
    # Los respaldos anteriores a "Datos del negocio" no tienen sitio: se conservan los actuales
    if isinstance(datos.get("sitio"), dict) and datos["sitio"]:
        resultado["sitio"] = datos["sitio"]
    return resultado


# ---------------------------------------------------------------------------
# Generación de páginas, metadatos y SEO
# ---------------------------------------------------------------------------

def es_ruta_relativa(imagen):
    return bool(imagen) and not re.match(r"^(https?:|data:|/)", imagen, re.I)


def url_absoluta(sitio, ruta):
    """Ruta relativa a publicado/ → URL absoluta (si hay URL pública configurada)."""
    if not es_ruta_relativa(ruta):
        return ruta
    return sitio["urlPublica"] + ruta if sitio["urlPublica"] else ruta


def precio_texto(precio, sitio):
    simbolo = "$" if sitio["moneda"] == "USD" else "S/"
    return f"{simbolo} {precio:,.2f}"


def slug(nombre):
    """"Audífonos Pro 14\"" → "audifonos-pro-14" (para enlaces legibles)."""
    import unicodedata
    base = unicodedata.normalize("NFD", nombre.lower())
    base = "".join(c for c in base if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:60]


def enlace_whatsapp(sitio, mensaje):
    return f"https://wa.me/{sitio['whatsapp']}?text={quote(mensaje)}" if sitio["whatsapp"] else ""


def json_ld(datos):
    # "</" escapado para que el JSON no pueda cerrar la etiqueta <script>
    return json.dumps(datos, ensure_ascii=False).replace("</", "<\\/")


def json_ld_producto(p, sitio, base=""):
    """`base` se antepone a las rutas relativas cuando no hay URL pública
    ("../" en p/<id>.html, "publicado/" en la copia de desarrollo)."""
    imagen = lambda i: url_absoluta(sitio, i) if sitio["urlPublica"] or not es_ruta_relativa(i) else base + i  # noqa: E731
    datos = {
        "@context": "https://schema.org",
        "@type": "Product",
        "sku": str(p["id"]),
        "name": p["nombre"],
        "description": p["detalle"] or p["descripcion"],
        "category": p["categoria"],
        "image": [imagen(i) for i in p["imagenes"]],
        "offers": {
            "@type": "Offer",
            "price": f"{p['precio']:.2f}",
            "priceCurrency": sitio["moneda"],
            "availability": "https://schema.org/OutOfStock" if p["estado"] == "agotado"
                            else "https://schema.org/InStock",
        },
    }
    if sitio["urlPublica"]:
        datos["offers"]["url"] = f"{sitio['urlPublica']}p/{p['id']}.html"
    return datos


def generar_pagina_producto(p, sitio):
    """Página ligera y estática de un producto: la que se comparte por WhatsApp/redes.

    Los buscadores y las vistas previas de WhatsApp/Facebook no ejecutan JS, así
    que esta página lleva en el HTML los datos, las etiquetas Open Graph y el
    JSON-LD. Un botón lleva al catálogo completo (galería con zoom).
    """
    e = html.escape
    marca = sitio["nombreMarca"]
    descripcion = p["descripcion"] or p["detalle"][:160]
    principal = p["imagenes"][0] if p["imagenes"] else ""
    url_pagina = f"{sitio['urlPublica']}p/{p['id']}.html" if sitio["urlPublica"] else ""
    catalogo = f"../#producto-{p['id']}-{slug(p['nombre'])}"
    mensaje = f"Hola, me interesa el producto *{p['nombre']}* ({precio_texto(p['precio'], sitio)}). ¿Está disponible?"
    if url_pagina:
        mensaje += f"\n{url_pagina}"
    wa = enlace_whatsapp(sitio, mensaje)
    rel = lambda ruta: ("../" + ruta) if es_ruta_relativa(ruta) else ruta  # noqa: E731

    og = [
        ("og:type", "product"), ("og:site_name", marca), ("og:title", p["nombre"]),
        ("og:description", f"{precio_texto(p['precio'], sitio)} · {descripcion}"),
    ]
    if principal:
        og.append(("og:image", url_absoluta(sitio, principal) if sitio["urlPublica"] else rel(principal)))
    if url_pagina:
        og.append(("og:url", url_pagina))
    metas = "\n  ".join(f'<meta property="{k}" content="{e(v)}" />' for k, v in og)

    oferta = (f'<s>{e(precio_texto(p["precioAnterior"], sitio))}</s> ' if p["precioAnterior"] else "")
    etiquetas = "".join([
        '<span class="et et--nuevo">Nuevo</span>' if p["nuevo"] else "",
        '<span class="et et--agotado">Agotado</span>' if p["estado"] == "agotado" else "",
    ])
    galeria = "".join(f'<img src="{e(rel(i))}" alt="{e(p["nombre"])} — ángulo {n + 1}" loading="lazy" />'
                      for n, i in enumerate(p["imagenes"][1:], start=1))
    specs = "".join(f"<tr><th>{e(k)}</th><td>{e(v)}</td></tr>" for k, v in p["specs"].items())

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{e(p["nombre"])} | {e(marca)}</title>
  <meta name="description" content="{e(descripcion)}" />
  {f'<link rel="canonical" href="{e(url_pagina)}" />' if url_pagina else ''}
  {metas}
  <meta name="twitter:card" content="summary_large_image" />
  <script type="application/ld+json">{json_ld(json_ld_producto(p, sitio, "../"))}</script>
  <style>
    body {{ margin: 0; font-family: system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; background: #f5f7fa; color: #1c2430; line-height: 1.5; }}
    main {{ max-width: 760px; margin: 0 auto; padding: 1.25rem; }}
    .caja {{ background: #fff; border: 1px solid #e3e8ef; border-radius: 16px; overflow: hidden; }}
    .principal {{ width: 100%; aspect-ratio: 4 / 3; object-fit: contain; background: #fff; display: block; }}
    .galeria {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .5rem; padding: 0 1rem; }}
    .galeria img {{ width: 100%; aspect-ratio: 1; object-fit: cover; border-radius: 10px; border: 1px solid #e3e8ef; }}
    .info {{ padding: 1.25rem; }}
    h1 {{ margin: .3rem 0; font-size: 1.5rem; }}
    .precio {{ font-size: 1.6rem; font-weight: 800; color: #1f6feb; }}
    .precio s {{ font-size: 1rem; color: #5b6675; font-weight: 500; }}
    .et {{ display: inline-block; margin-right: .3rem; padding: .15rem .6rem; border-radius: 999px; font-size: .75rem; font-weight: 700; text-transform: uppercase; }}
    .et--nuevo {{ background: #ecfdf3; color: #067647; }} .et--agotado {{ background: #fef3f2; color: #b42318; }}
    .cat {{ color: #1f6feb; font-size: .8rem; font-weight: 700; text-transform: uppercase; }}
    table {{ width: 100%; border-collapse: collapse; margin: 1rem 0; font-size: .92rem; }}
    th, td {{ text-align: left; padding: .5rem .7rem; border-bottom: 1px solid #e3e8ef; }} th {{ color: #5b6675; font-weight: 500; }}
    .botones {{ display: grid; gap: .6rem; margin-top: 1rem; }}
    .btn {{ display: block; padding: .9rem 1rem; border-radius: 10px; text-align: center; font-weight: 700; text-decoration: none; }}
    .btn--wa {{ background: #25d366; color: #fff; }} .btn--cat {{ background: #fff; color: #1c2430; border: 1px solid #e3e8ef; }}
    footer {{ text-align: center; color: #5b6675; font-size: .8rem; padding: 1.5rem; }}
  </style>
</head>
<body>
  <main>
    <article class="caja">
      {f'<img class="principal" src="{e(rel(principal))}" alt="{e(p["nombre"])}" />' if principal else ''}
      {f'<div class="galeria">{galeria}</div>' if galeria else ''}
      <div class="info">
        <span class="cat">{e(p["categoria"])}</span> {etiquetas}
        <h1>{e(p["nombre"])}</h1>
        <div class="precio">{oferta}{e(precio_texto(p["precio"], sitio))}</div>
        <p>{e(p["detalle"] or p["descripcion"])}</p>
        {f'<table>{specs}</table>' if specs else ''}
        <div class="botones">
          {f'<a class="btn btn--wa" href="{e(wa)}" target="_blank" rel="noopener">Consultar por WhatsApp</a>' if wa else ''}
          <a class="btn btn--cat" href="{e(catalogo)}">Ver en el catálogo (más fotos y zoom)</a>
        </div>
      </div>
    </article>
  </main>
  <footer>{e(marca)} · Precios referenciales sujetos a cambio.</footer>
</body>
</html>
"""


def generar_meta(lista, sitio, prefijo, csp=None):
    """Etiquetas del <head> de cada index.html: Open Graph, canonical y JSON-LD."""
    e = html.escape
    marca = sitio["nombreMarca"]
    descripcion = sitio["descripcion"] or f"Catálogo digital de {marca}. Consulta disponibilidad por WhatsApp."
    imagen = next((p["imagenes"][0] for p in lista if p["imagenes"]), "")
    imagen_og = url_absoluta(sitio, imagen) if sitio["urlPublica"] else (prefijo + imagen if es_ruta_relativa(imagen) else imagen)

    lineas = [
        META_INICIO + " (generado por servidor.py) -->",
        *([f'<meta http-equiv="Content-Security-Policy" content="{html.escape(csp)}" />'] if csp else []),
        f"<title>Catálogo Digital | {e(marca)}</title>",
        f'<meta name="description" content="{e(descripcion)}" />',
        '<meta property="og:type" content="website" />',
        f'<meta property="og:site_name" content="{e(marca)}" />',
        f'<meta property="og:title" content="Catálogo Digital | {e(marca)}" />',
        f'<meta property="og:description" content="{e(descripcion)}" />',
    ]
    if imagen_og:
        lineas.append(f'<meta property="og:image" content="{e(imagen_og)}" />')
    if sitio["urlPublica"]:
        lineas.append(f'<meta property="og:url" content="{e(sitio["urlPublica"])}" />')
        lineas.append(f'<link rel="canonical" href="{e(sitio["urlPublica"])}" />')
    lineas.append('<meta name="twitter:card" content="summary_large_image" />')

    tienda = {
        "@context": "https://schema.org",
        "@type": "Store",
        "name": sitio["razonSocial"] or marca,
        "description": descripcion,
        "currenciesAccepted": sitio["moneda"],
    }
    if sitio["urlPublica"]:
        tienda["url"] = sitio["urlPublica"]
    if sitio["telefono"] or sitio["whatsapp"]:
        tienda["telephone"] = sitio["telefono"] or f"+{sitio['whatsapp']}"
    if sitio["direccion"]:
        tienda["address"] = sitio["direccion"]
    if sitio["ruc"]:
        tienda["taxID"] = sitio["ruc"]
    lista_items = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": [
            {"@type": "ListItem", "position": n + 1, "item": json_ld_producto(p, sitio, prefijo)}
            for n, p in enumerate(lista)
        ],
    }
    lineas.append(f'<script type="application/ld+json">{json_ld([tienda, lista_items])}</script>')
    lineas.append(META_FIN)
    return "\n  ".join(lineas)


def generar_publicacion(lista, sitio):
    """Páginas por producto, sitemap.xml y robots.txt dentro de publicado/."""
    CARPETA_PAGINAS.mkdir(parents=True, exist_ok=True)
    ids = set()
    for p in lista:
        ids.add(f"{p['id']}.html")
        escribir_atomico(CARPETA_PAGINAS / f"{p['id']}.html", generar_pagina_producto(p, sitio))
    for pagina in CARPETA_PAGINAS.glob("*.html"):
        if re.match(r"^\d+\.html$", pagina.name) and pagina.name not in ids:
            pagina.unlink()

    robots = "User-agent: *\nAllow: /\n"
    sitemap = PUBLICADO / "sitemap.xml"
    if sitio["urlPublica"]:
        hoy = datetime.now().strftime("%Y-%m-%d")
        urls = [sitio["urlPublica"]] + [f"{sitio['urlPublica']}p/{p['id']}.html" for p in lista]
        cuerpo = "".join(f"  <url><loc>{html.escape(u)}</loc><lastmod>{hoy}</lastmod></url>\n" for u in urls)
        escribir_atomico(sitemap, '<?xml version="1.0" encoding="UTF-8"?>\n'
                         '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                         f"{cuerpo}</urlset>\n")
        robots += f"Sitemap: {sitio['urlPublica']}sitemap.xml\n"
    elif sitemap.exists():
        sitemap.unlink()  # sin URL pública no se puede generar un sitemap válido
    escribir_atomico(PUBLICADO / "robots.txt", robots)


# ---------------------------------------------------------------------------
# Escritura de los index.html
# ---------------------------------------------------------------------------

def escribir_atomico(ruta, contenido):
    """Escribe primero a un temporal y luego reemplaza: nunca queda un archivo a medias."""
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(contenido, encoding="utf-8", newline="")
    temporal.replace(ruta)


def json_para_script(texto_json):
    """Hace seguro un JSON para insertarlo dentro de <script>.

    Sin esto, un nombre como "</script><img onerror=...>" cerraría la etiqueta
    y ejecutaría código en la tienda (XSS). "<" solo aparece dentro de cadenas
    JSON, así que \\u003c es equivalente. U+2028/U+2029 por compatibilidad.
    """
    return (texto_json.replace("<", "\\u003c")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def generar_bloque(lista, sitio, prefijo):
    """Código JS que va entre los marcadores de cada index.html."""
    productos = [
        {**p, "imagenes": [prefijo + i if es_ruta_relativa(i) else i for i in p["imagenes"]]}
        for p in lista
    ]
    sangrar = lambda datos: json_para_script(json.dumps(datos, ensure_ascii=False, indent=2)).replace("\n", "\n    ")  # noqa: E731
    return (
        f"{MARCA_INICIO} (bloque generado por servidor.py: no lo edites a mano con el servidor activo)\n"
        f"    const PREFIJO_IMAGENES = {json.dumps(prefijo)};\n"
        f"    const SITIO = {sangrar(sitio)};\n"
        f"    const PRODUCTOS_INICIALES = {sangrar(productos)};\n"
        f"    {MARCA_FIN}"
    )


def quitar_admin(contenido):
    """Quita las zonas del panel (líneas entre ADMIN_INICIO y ADMIN_FIN, incluidas)."""
    salida, dentro = [], False
    for linea in contenido.split("\n"):
        if not dentro and ADMIN_INICIO in linea:
            dentro = True
        elif dentro and ADMIN_FIN in linea:
            dentro = False
        elif not dentro:
            salida.append(linea)
    resultado = "\n".join(salida)
    if dentro or ADMIN_FIN in resultado:
        raise RuntimeError("Los marcadores del panel de index.html no están balanceados.")
    for rastro in ("claveAdmin", 'id="vista-admin"', 'id="dialogo-login"'):
        if rastro in resultado:
            raise RuntimeError(f"La tienda publicada aún contiene «{rastro}»: revisa los marcadores del panel.")
    return resultado


def hashes_scripts(contenido):
    """SHA-256 (Base64) de cada <script> en línea ejecutable, para la política CSP."""
    return [base64.b64encode(hashlib.sha256(s.encode("utf-8")).digest()).decode()
            for s in re.findall(r"<script>(.*?)</script>", contenido, re.S)]


def politica_seguridad(hashes, sitio, cabecera=False):
    """Content-Security-Policy de la tienda publicada.

    Solo se ejecutan los scripts propios (por su hash) y, si está configurado,
    Google Analytics: un código inyectado no se ejecutaría aunque llegara al HTML.
    """
    ga = bool(sitio["ga4Id"])
    scripts = ["'self'"] + [f"'sha256-{h}'" for h in hashes] + (["https://www.googletagmanager.com"] if ga else [])
    conexiones = ["'self'"] + (["https://*.google-analytics.com", "https://*.analytics.google.com",
                                "https://www.googletagmanager.com"] if ga else [])
    partes = [
        "default-src 'self'",
        "script-src " + " ".join(scripts),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https:",
        "connect-src " + " ".join(conexiones),
        "font-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
    ]
    if cabecera:  # frame-ancestors no funciona en <meta>, solo como cabecera HTTP
        partes.append("frame-ancestors 'none'")
    return "; ".join(partes)


def generar_cabeceras(hashes, sitio):
    """Archivo _headers (Netlify y Cloudflare Pages) con las cabeceras de seguridad."""
    return (
        "# Generado por servidor.py: cabeceras de seguridad para Netlify / Cloudflare Pages.\n"
        "/*\n"
        f"  Content-Security-Policy: {politica_seguridad(hashes, sitio, cabecera=True)}\n"
        "  X-Content-Type-Options: nosniff\n"
        "  X-Frame-Options: DENY\n"
        "  Referrer-Policy: strict-origin-when-cross-origin\n"
        "  Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()\n"
        "  Strict-Transport-Security: max-age=31536000; includeSubDomains\n"
        "  Cross-Origin-Opener-Policy: same-origin\n"
    )


def escribir_catalogo(lista, sitio):
    """Reescribe la copia local (index.html) y genera la tienda publicada.

    index.html es la única fuente: publicado/index.html es la misma página sin
    el panel de administración, con sus propias rutas de imagen y con una
    política CSP que solo permite ejecutar los scripts propios.
    """
    patron = re.compile(re.escape(MARCA_INICIO) + r".*?" + re.escape(MARCA_FIN), re.S)
    patron_meta = re.compile(re.escape(META_INICIO) + r".*?" + re.escape(META_FIN), re.S)
    ruta_local = RAIZ / "index.html"
    contenido = ruta_local.read_text(encoding="utf-8")
    if len(patron.findall(contenido)) != 1 or len(patron_meta.findall(contenido)) != 1:
        raise RuntimeError(f"No se encontraron los marcadores generados en {ruta_local}.")

    local = patron.sub(lambda _: generar_bloque(lista, sitio, "publicado/"), contenido)
    local = patron_meta.sub(lambda _: generar_meta(lista, sitio, "publicado/"), local)

    publicado = patron.sub(lambda _: generar_bloque(lista, sitio, ""), quitar_admin(contenido))
    hashes = hashes_scripts(publicado)
    publicado = patron_meta.sub(
        lambda _: generar_meta(lista, sitio, "", csp=politica_seguridad(hashes, sitio)), publicado)

    escribir_atomico(ruta_local, local)
    escribir_atomico(PUBLICADO / "index.html", publicado)
    escribir_atomico(PUBLICADO / "_headers", generar_cabeceras(hashes, sitio))


def guardar_catalogo(datos):
    """Valida, respalda, guarda imágenes, reescribe las páginas y genera la publicación.

    `datos` puede ser {"productos": [...], "sitio": {...}} o, por compatibilidad,
    solo la lista de productos (en ese caso se conservan los datos del negocio).
    Devuelve {"productos": [...], "sitio": {...}} con las rutas definitivas.
    """
    if isinstance(datos, list):
        datos = {"productos": datos}
    if not isinstance(datos, dict) or not isinstance(datos.get("productos"), list):
        raise ErrorValidacion("Se esperaba una lista de productos.")

    originales = datos["productos"]
    lista = asegurar_ids([normalizar_producto(p) for p in originales])

    with candado:
        sitio = normalizar_sitio(datos["sitio"] if "sitio" in datos else leer_bloque()[1])
        crear_respaldo()
        for p, original in zip(lista, originales):
            miniaturas = original.get("imagenesMin") if isinstance(original.get("imagenesMin"), list) else []
            p["imagenes"] = [
                guardar_imagen(p, imagen, miniaturas[n] if n < len(miniaturas) else None)
                for n, imagen in enumerate(p["imagenes"])
            ]
        escribir_catalogo(lista, sitio)
        generar_publicacion(lista, sitio)
        archivar_imagenes_huerfanas(lista)
    return {"productos": lista, "sitio": sitio}


# ---------------------------------------------------------------------------
# Métricas
# ---------------------------------------------------------------------------

# Instantes de los últimos eventos recibidos (para limitar su frecuencia)
eventos_recientes = deque()


def evento_permitido_por_frecuencia():
    """True si en el último minuto llegaron menos de MAX_EVENTOS_POR_MINUTO eventos."""
    ahora = time.monotonic()
    with candado_metricas:
        while eventos_recientes and ahora - eventos_recientes[0] > 60:
            eventos_recientes.popleft()
        if len(eventos_recientes) >= MAX_EVENTOS_POR_MINUTO:
            return False
        eventos_recientes.append(ahora)
        return True


def leer_metricas():
    try:
        return json.loads(ARCHIVO_METRICAS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"desde": datetime.now().isoformat(timespec="seconds"), "totales": {}, "productos": {}}


def registrar_evento(evento):
    if not isinstance(evento, dict) or evento.get("tipo") not in EVENTOS_PERMITIDOS:
        raise ErrorValidacion("Evento no válido.")
    tipo = evento["tipo"]
    ids = evento.get("ids") if isinstance(evento.get("ids"), list) else [evento.get("id")]
    ids = [str(int(i)) for i in ids if isinstance(i, (int, str)) and str(i).isdigit()][:100]

    with candado_metricas:
        metricas = leer_metricas()
        metricas["totales"][tipo] = metricas["totales"].get(tipo, 0) + 1
        for id_ in ids:
            por_producto = metricas["productos"].setdefault(id_, {})
            por_producto[tipo] = por_producto.get(tipo, 0) + 1
        ARCHIVO_METRICAS.parent.mkdir(exist_ok=True)
        escribir_atomico(ARCHIVO_METRICAS, json.dumps(metricas, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------------------
# Servidor HTTP
# ---------------------------------------------------------------------------

class Manejador(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(RAIZ), **kwargs)

    def end_headers(self):
        # Sin caché: así el navegador siempre lee el catálogo recién guardado
        self.send_header("Cache-Control", "no-store")
        # Cabeceras de seguridad: sin adivinar tipos de archivo, sin marcos de
        # otras webs (clickjacking) y sin enviar la dirección local a terceros
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        super().end_headers()

    # --- Protección contra DNS rebinding y acceso a archivos internos ---

    def hosts_permitidos(self):
        puerto = self.server.server_address[1]
        return {f"127.0.0.1:{puerto}", f"localhost:{puerto}"}

    def host_valido(self):
        """Una web maliciosa puede hacer que su dominio apunte a 127.0.0.1 (DNS
        rebinding); en ese caso la cabecera Host trae su dominio y se rechaza."""
        return self.headers.get("Host", "") in self.hosts_permitidos()

    def rechazar_host(self):
        self.responder_json(421, {"error": "Host no permitido."})

    @staticmethod
    def ruta_publica(ruta):
        """Solo se sirven la copia local, la tienda publicada y la API.
        servidor.py, respaldos/, datos/, docs/… no se pueden descargar."""
        ruta = posixpath.normpath(unquote(ruta))
        return ruta in ("/", "/index.html", "/publicado") or ruta.startswith("/publicado/")

    def send_head(self):
        if not self.ruta_publica(urlsplit(self.path).path):
            self.send_error(404, "Archivo no encontrado")
            return None
        return super().send_head()

    def do_HEAD(self):
        if not self.host_valido():
            return self.rechazar_host()
        return super().do_HEAD()

    def responder_json(self, estado, contenido):
        cuerpo = json.dumps(contenido, ensure_ascii=False).encode("utf-8")
        self.send_response(estado)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def origen_permitido(self):
        # Solo se aceptan escrituras de la propia página, servida desde
        # 127.0.0.1 o localhost (otra web abierta en el navegador no puede
        # modificar el catálogo). Los navegadores siempre envían Origin en PUT/POST.
        origen = urlsplit(self.headers.get("Origin") or "")
        return origen.scheme == "http" and origen.netloc in self.hosts_permitidos()

    def leer_json(self, maximo):
        try:
            largo = int(self.headers.get("Content-Length", 0))
        except ValueError:
            largo = 0
        if largo <= 0 or largo > maximo:
            raise ErrorValidacion("La petición está vacía o es demasiado grande.")
        try:
            return json.loads(self.rfile.read(largo).decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ErrorValidacion("Los datos enviados no son JSON válido.")

    def ejecutar(self, accion, descripcion):
        """Ejecuta una acción de escritura y traduce los errores a respuestas JSON."""
        if not self.host_valido():
            return self.rechazar_host()
        if not self.origen_permitido():
            return self.responder_json(403, {"error": "Origen no permitido."})
        try:
            return self.responder_json(200, accion())
        except ErrorValidacion as error:
            return self.responder_json(400, {"error": str(error)})
        except Exception as error:  # noqa: BLE001 - se informa al panel
            self.log_error("Error al %s: %r", descripcion, error)
            return self.responder_json(500, {"error": f"No se pudo {descripcion}."})

    def do_GET(self):
        if not self.host_valido():
            return self.rechazar_host()
        ruta = urlsplit(self.path).path
        if ruta == "/api/estado":
            return self.responder_json(200, {"modo": "proyecto"})
        if ruta == "/api/respaldos":
            return self.responder_json(200, {"respaldos": listar_respaldos()})
        if ruta == "/api/metricas":
            return self.responder_json(200, leer_metricas())
        return super().do_GET()

    def do_PUT(self):
        if urlsplit(self.path).path != "/api/productos":
            return self.responder_json(404, {"error": "Ruta no encontrada."})

        def accion():
            resultado = guardar_catalogo(self.leer_json(TAMANO_MAX_PETICION))
            self.log_message("Catálogo guardado: %d productos", len(resultado["productos"]))
            return resultado

        return self.ejecutar(accion, "guardar el catálogo en el proyecto")

    def do_POST(self):
        ruta = urlsplit(self.path).path
        if ruta == "/api/evento":
            if self.host_valido() and not evento_permitido_por_frecuencia():
                return self.responder_json(429, {"error": "Demasiados eventos."})

            def accion():
                registrar_evento(self.leer_json(TAMANO_MAX_EVENTO))
                return {"ok": True}
            return self.ejecutar(accion, "registrar el evento")

        if ruta == "/api/respaldos/restaurar":
            def accion():
                nombre = self.leer_json(1024).get("nombre")
                resultado = guardar_catalogo(leer_respaldo(nombre))
                self.log_message("Respaldo restaurado: %s", nombre)
                return resultado
            return self.ejecutar(accion, "restaurar el respaldo")

        return self.responder_json(404, {"error": "Ruta no encontrada."})

    def log_message(self, formato, *args):
        # Los eventos de métricas son muy frecuentes: no se muestran en la consola
        if "/api/evento" in (self.path or "") and formato.startswith('"'):
            return
        super().log_message(formato, *args)


class Servidor(ThreadingHTTPServer):
    # En Windows, SO_REUSEADDR permite que dos servidores escuchen en el mismo
    # puerto; se desactiva allí para detectar si la tienda ya está en ejecución.
    allow_reuse_address = sys.platform != "win32"
    daemon_threads = True


def main():
    argumentos = [a for a in sys.argv[1:] if not a.startswith("--")]
    abrir_navegador = "--abrir" in sys.argv[1:]
    puerto = int(argumentos[0]) if argumentos else 8000
    url_tienda = f"http://127.0.0.1:{puerto}/"              # copia local con el panel
    url_publicada = f"http://127.0.0.1:{puerto}/publicado/"  # tal como se sube al hosting

    try:
        servidor = Servidor(("127.0.0.1", puerto), Manejador)
    except OSError:
        print(f"El puerto {puerto} ya está en uso: probablemente la tienda ya está en ejecución.")
        print(f"Ábrela en {url_tienda} o usa otro puerto: python servidor.py 8080")
        if abrir_navegador:
            webbrowser.open(url_tienda)
        sys.exit(1)

    print(f"Tienda con panel de administración:  {url_tienda}")
    print(f"Vista previa de la tienda publicada: {url_publicada}")
    print("Los cambios del panel de administración se guardan en el proyecto.")
    print("Para detener el servidor, cierra esta ventana o pulsa Ctrl+C.")
    if abrir_navegador:
        webbrowser.open(url_tienda)  # el servidor ya escucha, así que la página carga
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
