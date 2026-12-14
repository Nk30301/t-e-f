"""Integración con Google Sheets para las reservas del portal.

La hoja "Time for Events" es la fuente de verdad de:
  * Suscriptores -> registro / login de clientes del portal.
  * Reservas     -> solicitudes de reserva y, a la vez, notificaciones del sistema.

No se guardan estos datos en SQLite: todo se lee y escribe en la planilla.
"""

import json
import logging
import os
import re
import threading
import time
import unicodedata
from datetime import datetime, timedelta, date
from urllib.parse import quote

import urllib3.util.connection as _urllib3_connection
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

try:
    from zoneinfo import ZoneInfo

    _TZ = ZoneInfo("America/Argentina/Buenos_Aires")
except Exception:  # pragma: no cover - respaldo si falta la base de zonas
    _TZ = None

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.environ.get(
    "TFE_CREDENTIALS_FILE", os.path.join(BASE_DIR, "credentials_tfe.json")
)
SHEET_ID = os.environ.get(
    "TFE_SHEET_ID", "1eqGbDknmKZtgrwr1YxmMxzq0xOlHMADbDadIiYCcmco"
)

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
API = "https://sheets.googleapis.com/v4/spreadsheets"

TAB_RESERVAS = "Reservas"
TAB_SUSCRIPTORES = "Suscriptores"

RESERVAS_HEADERS = [
    "Fecha de solicitud",
    "Nombre",
    "Apellido",
    "DNI",
    "WhatsApp",
    "Fecha de la reserva",
    "Hora de la reserva",
    "Cantidad de personas",
    "Notas",
    "Estado",
    "Leída",
    "Reservado por",
]

SUSCRIPTORES_HEADERS = [
    "Fecha de registro",
    "Nombre",
    "Apellido",
    "DNI",
    "Fecha de nacimiento",
    "WhatsApp",
    "Horario de trabajo",
    "Preferencial",
]

# Encabezados heredados de la versión anterior ("Turnos"). Se renombran en la
# propia planilla para conservar las filas ya cargadas.
_HEADER_RENAMES = {
    "fecha del turno": "Fecha de la reserva",
    "hora del turno": "Hora de la reserva",
}

# Horarios válidos para la disponibilidad del suscriptor. "Ninguno" es una
# opción explícita del registro: el suscriptor no trabaja en ninguno de los dos.
HORARIOS_TRABAJO = ("Mañana", "Tarde", "Ninguno")

CACHE_TTL = 30  # segundos que se reutilizan las lecturas sin volver a Google
STALE_TTL = 900  # segundos que se conserva lo último leído si Google falla
REQUEST_TIMEOUT = (4, 8)  # (conexión, lectura) en segundos

# Cortacircuitos: si Google no responde, dejamos de intentar por un rato para
# que las páginas carguen al instante con los datos que ya están en caché.
_FAIL_THRESHOLD = 2
_FAIL_COOLDOWN = 30  # segundos
_fail_count = 0
_fail_until = 0.0
_fail_lock = threading.Lock()

# En algunos equipos Windows el rango de puertos efímeros se agota y las
# conexiones salientes fallan con WinError 10048. Como respaldo, reintentamos
# usando puertos explícitos fuera del rango dinámico.
_FALLBACK_PORTS = tuple(range(30000, 30012))
_ORIGINAL_CREATE_CONNECTION = _urllib3_connection.create_connection

_cache = {}
_cache_lock = threading.Lock()
_key_locks = {}
_key_locks_lock = threading.Lock()
_stale_since = {}
_stale_lock = threading.Lock()
_refreshing = set()
_refreshing_lock = threading.Lock()
_version = 0
_version_lock = threading.Lock()
_session = None
_session_lock = threading.Lock()
_headers_ready = set()
_sheet_ids = {}


class TfeError(Exception):
    """Error controlado que se puede mostrar al usuario."""


# ==================== CONEXIÓN GOOGLE ====================


def _install_fallback_connection():
    """Instala una sola vez el respaldo de puertos para salidas a internet.

    Antes se parcheaba la función global en cada request y se serializaba todo
    con un lock, lo que hacía que una conexión lenta bloqueara a las demás.
    Ahora el parche se aplica una sola vez y es seguro entre hilos.
    """
    if getattr(_urllib3_connection.create_connection, "_tfe_patched", False):
        return

    def patched(address, timeout=None, source_address=None, socket_options=None):
        if timeout is None:
            timeout = _urllib3_connection._DEFAULT_TIMEOUT
        try:
            return _ORIGINAL_CREATE_CONNECTION(
                address, timeout, source_address, socket_options
            )
        except OSError as exc:
            if getattr(exc, "winerror", None) != 10048:
                raise
            last = exc
            deadline = time.time() + 8
            for port in _FALLBACK_PORTS:
                if time.time() > deadline:
                    break
                try:
                    return _ORIGINAL_CREATE_CONNECTION(
                        address,
                        min(float(timeout or 5), 5),
                        ("0.0.0.0", port),
                        socket_options,
                    )
                except OSError as exc2:
                    last = exc2
                    if getattr(exc2, "winerror", None) != 10048:
                        raise
            raise last

    patched._tfe_patched = True
    _urllib3_connection.create_connection = patched


_install_fallback_connection()


def _puede_intentar():
    with _fail_lock:
        return time.time() >= _fail_until


def _registrar_fallo():
    global _fail_count, _fail_until
    with _fail_lock:
        _fail_count += 1
        if _fail_count >= _FAIL_THRESHOLD:
            _fail_until = time.time() + _FAIL_COOLDOWN
            _fail_count = 0


def _registrar_exito():
    global _fail_count, _fail_until
    with _fail_lock:
        _fail_count = 0
        _fail_until = 0.0


def _get_session():
    global _session
    with _session_lock:
        if _session is None:
            # En Render (u otro PaaS) no hay archivo: se puede pegar el JSON
            # completo de la cuenta de servicio en la variable de entorno
            # TFE_CREDENTIALS_JSON. Si no, se usa el archivo local.
            _json = (os.environ.get("TFE_CREDENTIALS_JSON") or "").strip()
            if not _json and not os.path.exists(CREDENTIALS_FILE):
                raise TfeError(
                    "No se encontró el archivo de credenciales de Google "
                    "(credentials_tfe.json)."
                )
            try:
                if _json:
                    creds = service_account.Credentials.from_service_account_info(
                        json.loads(_json), scopes=SCOPES
                    )
                else:
                    creds = service_account.Credentials.from_service_account_file(
                        CREDENTIALS_FILE, scopes=SCOPES
                    )
            except TfeError:
                raise
            except Exception as exc:
                raise TfeError(
                    "Las credenciales de Google no son válidas: %s" % exc
                ) from exc
            _session = AuthorizedSession(creds)
        return _session


def _request(method, path, **kwargs):
    if not _puede_intentar():
        raise TfeError(
            "Google Sheets no está disponible en este momento. "
            "Se muestran los últimos datos guardados."
        )

    url = API + "/" + SHEET_ID + path
    session = _get_session()
    try:
        response = session.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
    except TfeError:
        raise
    except Exception as exc:
        _registrar_fallo()
        logger.warning("Error de conexión con Google Sheets: %s", exc)
        raise TfeError(
            "No se pudo conectar con Google Sheets. Verificá la conexión a internet."
        ) from exc

    if response.status_code >= 400:
        try:
            detail = response.json().get("error", {}).get("message", "")
        except Exception:
            detail = ""
        logger.warning(
            "Google Sheets respondió %s: %s", response.status_code, detail or response.text[:300]
        )
        if response.status_code in (401, 403):
            raise TfeError(
                "La planilla no está compartida con el bot o no tiene permiso de edición."
            )
        if response.status_code == 429 or response.status_code >= 500:
            _registrar_fallo()
        raise TfeError("Google Sheets rechazó la operación. Intentá nuevamente.")

    _registrar_exito()
    if not response.content:
        return {}
    try:
        return response.json()
    except Exception:
        return {}


# ==================== UTILIDADES ====================


def _hoy_local():
    return _ahora_local().date()


def _ahora_local():
    if _TZ is not None:
        return datetime.now(_TZ).replace(tzinfo=None, microsecond=0)
    return datetime.now().replace(microsecond=0)


def _norm(text):
    """Minúsculas, sin acentos ni espacios extra, para comparar."""
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text).strip().lower()


def _solo_digitos(text):
    return re.sub(r"\D", "", str(text or ""))


def _limpiar_texto(text, max_len=120):
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text[:max_len]


def _parse_timestamp(value):
    """Convierte el texto de la hoja a datetime (naive)."""
    value = str(value or "").strip()
    for fmt in (
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d/%m/%Y",
    ):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def parse_timestamp(value):
    """Versión pública de _parse_timestamp para las rutas de la app."""
    return _parse_timestamp(value)


def _parse_fecha(value):
    """Convierte una fecha de la planilla a date. Acepta varios formatos."""
    value = str(value or "").strip()
    if not value:
        return None
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def parse_fecha(value):
    """Versión pública de _parse_fecha para las rutas de la app."""
    return _parse_fecha(value)


def _fecha_nacimiento_normalizada(value):
    """Valida y normaliza la fecha de nacimiento como DD/MM/AAAA."""
    fecha = _parse_fecha(value)
    if fecha is None:
        raise TfeError("Ingresá tu fecha de nacimiento.")
    hoy = _hoy_local()
    if fecha > hoy:
        raise TfeError("La fecha de nacimiento no puede ser futura.")
    if fecha.year < 1900:
        raise TfeError("Revisá la fecha de nacimiento.")
    return fecha.strftime("%d/%m/%Y")


def _bool_leida(value):
    return _norm(value) in {"si", "sí", "yes", "true", "1", "x", "leida", "leída"}


def _cache_get(key, ttl=CACHE_TTL):
    with _cache_lock:
        item = _cache.get(key)
        if item and (time.time() - item[0]) < ttl:
            return item[1]
    return None


def _cache_get_stale(key, ttl=STALE_TTL):
    """Devuelve el último valor guardado aunque ya haya vencido el TTL."""
    with _cache_lock:
        item = _cache.get(key)
        if item and (time.time() - item[0]) < ttl:
            return item[1]
    return None


def _cache_set(key, value):
    with _cache_lock:
        _cache[key] = (time.time(), value)


def _version_actual():
    with _version_lock:
        return _version


def _cache_clear(prefix=""):
    """Borra las lecturas para forzar una consulta nueva en el próximo pedido.

    Se usa después de escribir en la planilla: así el siguiente listado ya
    incluye el cambio recién guardado. También invalida cualquier lectura que
    haya quedado en curso, para no volver a guardar datos viejos.
    """
    global _version
    with _cache_lock:
        for key in list(_cache):
            if key.startswith(prefix):
                _cache.pop(key, None)
    with _version_lock:
        _version += 1


def _key_lock(key):
    """Lock por pestaña para que dos requests no consulten Google a la vez."""
    with _key_locks_lock:
        return _key_locks.setdefault(key, threading.Lock())


def _marcar_stale(tab):
    with _stale_lock:
        _stale_since[tab] = time.time()


def _marcar_fresco(tab):
    with _stale_lock:
        _stale_since.pop(tab, None)


def esta_desactualizado(tab):
    """True si la última lectura de la pestaña salió de la caché de respaldo."""
    with _stale_lock:
        return tab in _stale_since


# ==================== LECTURA / ESCRITURA BÁSICA ====================


def _values(tab, cell_range="A1:Z2000"):
    rng = "%s!%s" % (tab, cell_range)
    data = _request(
        "GET",
        "/values/%s" % quote(rng, safe=""),
        params={"majorDimension": "ROWS"},
    )
    return data.get("values", [])


def _append_row(tab, values):
    rng = "%s!A1" % tab
    _request(
        "POST",
        "/values/%s:append" % quote(rng, safe=""),
        params={
            "valueInputOption": "RAW",
            "insertDataOption": "INSERT_ROWS",
        },
        json={"majorDimension": "ROWS", "values": [values]},
    )
    _cache_clear(tab)


def _update_values(rng, values):
    _request(
        "PUT",
        "/values/%s" % quote(rng, safe=""),
        params={"valueInputOption": "RAW"},
        json={"majorDimension": "ROWS", "values": values},
    )


def _batch_update(data):
    _request(
        "POST",
        "/values:batchUpdate",
        json={"valueInputOption": "RAW", "data": data},
    )


def _ensure_headers(tab, headers):
    """Alinea la fila de encabezados con la estructura esperada.

    Si la pestaña todavía no tiene datos, reescribe los encabezados para
    dejar exactamente las columnas necesarias (por ejemplo, al reemplazar
    "Horario de trabajo" por "Cantidad de personas"). Si ya hay datos, solo
    agrega las columnas faltantes al final para no perder información.
    """
    if tab in _headers_ready:
        return

    rows = _values(tab, "A1:Z200")
    if not rows or not any(str(c).strip() for c in rows[0]):
        _append_row(tab, headers)
        _headers_ready.add(tab)
        return

    header_row = [str(c).strip() for c in rows[0]]
    while header_row and not header_row[-1]:
        header_row.pop()

    renamed = False
    for idx, name in enumerate(header_row):
        nuevo = _HEADER_RENAMES.get(_norm(name))
        if nuevo and nuevo != name:
            _update_values("%s!%s1" % (tab, _col_letter(idx + 1)), [[nuevo]])
            header_row[idx] = nuevo
            renamed = True
    if renamed:
        _cache_clear(tab)

    existing_norm = [_norm(h) for h in header_row]
    desired_norm = [_norm(h) for h in headers]
    has_data = any(any(str(c).strip() for c in row) for row in rows[1:])

    if not has_data:
        if existing_norm != desired_norm:
            total = max(len(header_row), len(headers))
            values = list(headers) + [""] * (total - len(headers))
            _update_values("%s!A1:%s1" % (tab, _col_letter(total)), [values])
            _cache_clear(tab)
        _headers_ready.add(tab)
        return

    existing_set = set(existing_norm)
    missing = [h for h in headers if _norm(h) not in existing_set]
    if missing:
        # Agrega las columnas que falten al final, sin tocar las existentes.
        start = len(header_row) + 1
        end = start + len(missing) - 1
        rng = "%s!%s1:%s1" % (tab, _col_letter(start), _col_letter(end))
        _update_values(rng, [missing])
        _cache_clear(tab)

    extra = [h for h in header_row if _norm(h) not in set(desired_norm)]
    if extra:
        logger.info(
            "La pestaña %s conserva columnas extra: %s", tab, ", ".join(extra)
        )
    _headers_ready.add(tab)


def _col_letter(index):
    """1 -> A, 27 -> AA."""
    letters = ""
    while index > 0:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _sheet_gid(tab):
    """Devuelve el sheetId interno de una pestaña (para borrar filas)."""
    if tab in _sheet_ids:
        return _sheet_ids[tab]

    meta = _request(
        "GET",
        "",
        params={"fields": "sheets.properties(sheetId,title)"},
    )
    for sheet in meta.get("sheets", []):
        props = sheet.get("properties", {})
        title = props.get("title")
        if title:
            _sheet_ids[title] = props.get("sheetId")
    return _sheet_ids.get(tab)


def _columna_por_nombre(tab, header):
    rows = _values(tab, "A1:Z1")
    if rows:
        for i, name in enumerate(rows[0], start=1):
            if _norm(name) == _norm(header):
                return _col_letter(i)
    return None


def _actualizar_celdas(tab, fila, cambios):
    """Actualiza varias celdas de una fila en una sola tanda."""
    data = []
    for header, value in cambios.items():
        columna = _columna_por_nombre(tab, header)
        if not columna:
            continue
        data.append(
            {
                "range": "%s!%s%d" % (tab, columna, int(fila)),
                "values": [[value]],
            }
        )
    if not data:
        raise TfeError("No se encontraron las columnas para actualizar la reserva.")
    _batch_update(data)
    _cache_clear(tab)


def _fila_por_encabezado(tab, headers, values):
    """Ordena los valores según los encabezados reales de la pestaña.

    Si la hoja conserva columnas de una versión anterior, la fila se escribe
    respetando ese orden para no mezclar datos. Las columnas que no
    correspondan quedan vacías.
    """
    rows = _values(tab, "A1:Z1")
    actuales = [str(c).strip() for c in rows[0]] if rows else []
    if not actuales:
        return list(values)

    por_nombre = {_norm(h): v for h, v in zip(headers, values)}
    fila = [por_nombre.get(_norm(h), "") for h in actuales]
    existentes = {_norm(h) for h in actuales}
    for header in headers:
        if _norm(header) not in existentes:
            fila.append(por_nombre.get(_norm(header), ""))
    return fila


def _parse_rows(headers, rows, only_unread=False):
    if not rows:
        return []

    header_row = [str(c).strip() for c in rows[0]]
    index = {}
    for i, name in enumerate(header_row):
        index.setdefault(_norm(name), i)

    result = []
    for offset, row in enumerate(rows[1:], start=2):
        if not any(str(c).strip() for c in row):
            continue

        def cell(header):
            pos = index.get(_norm(header))
            if pos is None or pos >= len(row):
                return ""
            return row[pos]

        item = {header: str(cell(header)).strip() for header in headers}
        item["_row"] = offset
        item["_leida"] = _bool_leida(item.get("Leída"))
        if only_unread and item["_leida"]:
            continue
        result.append(item)
    return result


def _leer_de_google(tab, headers, cache_key, only_unread, version):
    """Lee la pestaña y actualiza la cache.

    `version` es el contador de invalidaciones al momento de empezar: si hubo
    una escritura mientras leíamos, no guardamos el resultado viejo.
    """
    try:
        _ensure_headers(tab, headers)
        rows = _values(tab, "A1:Z2000")
        result = _parse_rows(headers, rows, only_unread=only_unread)
    except TfeError:
        _marcar_stale(tab)
        raise
    if _version_actual() == version:
        _cache_set(cache_key, result)
        _marcar_fresco(tab)
    return result


def _refrescar_en_segundo_plano(tab, headers, cache_key, only_unread, version):
    with _refreshing_lock:
        if cache_key in _refreshing:
            return
        _refreshing.add(cache_key)

    def trabajo():
        try:
            with _key_lock(cache_key):
                _leer_de_google(tab, headers, cache_key, only_unread, version)
        except TfeError:
            pass
        except Exception:
            logger.exception("Error actualizando la pestaña %s en segundo plano", tab)
        finally:
            with _refreshing_lock:
                _refreshing.discard(cache_key)

    threading.Thread(target=trabajo, daemon=True).start()


def _read_table(tab, headers, use_cache=True, only_unread=False):
    cache_key = "%s:%s" % (tab, "unread" if only_unread else "all")
    if use_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

        # Datos vencidos pero todavía confiables: se devuelven al instante y se
        # actualizan en segundo plano, así la página nunca espera a Google.
        stale = _cache_get_stale(cache_key)
        if stale is not None:
            _refrescar_en_segundo_plano(
                tab, headers, cache_key, only_unread, _version_actual()
            )
            return stale

    # Un solo request por pestaña: si llegan varios a la vez (por ejemplo, la
    # página de reservas pide datos de reservas y clientes), esperan a que
    # termine el primero y comparten el resultado cacheado.
    with _key_lock(cache_key):
        if use_cache:
            cached = _cache_get(cache_key)
            if cached is not None:
                return cached

        try:
            return _leer_de_google(
                tab, headers, cache_key, only_unread, _version_actual()
            )
        except TfeError:
            stale = _cache_get_stale(cache_key)
            if stale is not None:
                logger.warning(
                    "No se pudo leer la pestaña %s; se usan datos guardados.", tab
                )
                return stale
            raise


# ==================== SUSCRIPTORES ====================


def listar_suscriptores(use_cache=True):
    suscriptores = _read_table(
        TAB_SUSCRIPTORES, SUSCRIPTORES_HEADERS, use_cache=use_cache
    )
    for sub in suscriptores:
        sub["_preferencial"] = _bool_leida(sub.get("Preferencial"))
        horario = _norm(sub.get("Horario de trabajo"))
        if "manana" in horario:
            sub["_horario"] = "Mañana"
        elif "tarde" in horario:
            sub["_horario"] = "Tarde"
        elif "ninguno" in horario:
            sub["_horario"] = "Ninguno"
        else:
            sub["_horario"] = sub.get("Horario de trabajo", "")
        nacimiento = _parse_fecha(sub.get("Fecha de nacimiento"))
        sub["_nacimiento"] = nacimiento
        sub["_nacimiento_txt"] = (
            nacimiento.strftime("%d/%m/%Y") if nacimiento else ""
        )
    return suscriptores


def marcar_preferencial(dni, preferencial):
    """Marca o desmarca un suscriptor como cliente preferencial."""
    dni = _solo_digitos(dni)
    if not dni:
        raise TfeError("Suscriptor inválido.")

    for sub in listar_suscriptores(use_cache=False):
        if _solo_digitos(sub.get("DNI")) != dni:
            continue

        columna = _columna_por_nombre(TAB_SUSCRIPTORES, "Preferencial")
        if not columna:
            _ensure_headers(TAB_SUSCRIPTORES, SUSCRIPTORES_HEADERS)
            columna = _columna_por_nombre(TAB_SUSCRIPTORES, "Preferencial")
        if not columna:
            raise TfeError("No se encontró la columna Preferencial en la planilla.")

        valor = "Sí" if preferencial else "No"
        _update_values(
            "%s!%s%d" % (TAB_SUSCRIPTORES, columna, sub["_row"]), [[valor]]
        )
        _cache_clear(TAB_SUSCRIPTORES)
        sub["Preferencial"] = valor
        sub["_preferencial"] = bool(preferencial)
        logger.info(
            "Suscriptor %s %s marcado preferencial: %s",
            sub.get("Nombre"), sub.get("Apellido"), valor,
        )
        return sub

    raise TfeError("No encontramos ese DNI entre los registrados.")


def buscar_suscriptor(dni):
    dni = _solo_digitos(dni)
    if not dni:
        return None
    for sub in listar_suscriptores(use_cache=False):
        if _solo_digitos(sub.get("DNI")) == dni:
            return sub
    return None


def registrar_suscriptor(data):
    """Registra un suscriptor nuevo y devuelve sus datos normalizados."""
    nombre = _limpiar_texto(data.get("nombre"), 60)
    apellido = _limpiar_texto(data.get("apellido"), 60)
    dni = _solo_digitos(data.get("dni"))
    telefono = _limpiar_texto(data.get("telefono"), 30)
    horario = _limpiar_texto(data.get("horario"), 20).capitalize()
    if horario == "Manana":
        horario = "Mañana"
    if horario == "Ninguno":
        horario = "Ninguno" 
    nacimiento = _fecha_nacimiento_normalizada(
        data.get("nacimiento") or data.get("fecha_nacimiento")
    )

    if len(nombre) < 2:
        raise TfeError("Ingresá tu nombre.")
    if len(apellido) < 2:
        raise TfeError("Ingresá tu apellido.")
    if not (6 <= len(dni) <= 9):
        raise TfeError("El DNI debe tener entre 6 y 9 números.")
    if len(_solo_digitos(telefono)) < 6:
        raise TfeError("Ingresá un número de WhatsApp válido.")
    if horario not in HORARIOS_TRABAJO:
        raise TfeError("Indicá si trabajás de mañana, de tarde o ninguno.")

    if buscar_suscriptor(dni):
        raise TfeError("Ese DNI ya está registrado. Probá iniciar sesión.")

    _ensure_headers(TAB_SUSCRIPTORES, SUSCRIPTORES_HEADERS)
    row = _fila_por_encabezado(
        TAB_SUSCRIPTORES,
        SUSCRIPTORES_HEADERS,
        [
            _ahora_local().strftime("%d/%m/%Y %H:%M:%S"),
            nombre,
            apellido,
            dni,
            nacimiento,
            telefono,
            horario,
            "No",
        ],
    )
    _append_row(TAB_SUSCRIPTORES, row)
    _cache_clear(TAB_SUSCRIPTORES)
    logger.info("Suscriptor registrado: %s %s (DNI %s)", nombre, apellido, dni)
    return {
        "nombre": nombre,
        "apellido": apellido,
        "dni": dni,
        "telefono": telefono,
        "horario": horario,
        "nacimiento": nacimiento,
        "fecha_nacimiento": nacimiento,
    }


def login_suscriptor(nombre, dni):
    """Valida nombre + DNI contra la pestaña Suscriptores."""
    nombre_norm = _norm(nombre)
    dni = _solo_digitos(dni)
    if not nombre_norm or not dni:
        raise TfeError("Ingresá tu nombre y DNI.")

    for sub in listar_suscriptores(use_cache=False):
        if _solo_digitos(sub.get("DNI")) != dni:
            continue
        registrado = _norm(sub.get("Nombre"))
        completo = _norm("%s %s" % (sub.get("Nombre", ""), sub.get("Apellido", "")))
        if nombre_norm in (registrado, completo) or completo.startswith(nombre_norm + " "):
            nacimiento = _parse_fecha(sub.get("Fecha de nacimiento"))
            return {
                "nombre": sub.get("Nombre", ""),
                "apellido": sub.get("Apellido", ""),
                "dni": _solo_digitos(sub.get("DNI")),
                "telefono": sub.get("WhatsApp", ""),
                "horario": sub.get("Horario de trabajo", ""),
                "nacimiento": (
                    nacimiento.strftime("%d/%m/%Y") if nacimiento else ""
                ),
                "fecha_nacimiento": (
                    nacimiento.strftime("%d/%m/%Y") if nacimiento else ""
                ),
            }
        raise TfeError("El nombre no coincide con el DNI registrado.")

    raise TfeError("No encontramos ese DNI. Registrate primero.")


def _buscar_fila_suscriptor_por_dni(dni):
    dni = _solo_digitos(dni)
    rows = _values(TAB_SUSCRIPTORES, "A1:Z2000")
    if not rows:
        return None, None
    header_row = [str(c).strip() for c in rows[0]]
    index = {}
    for i, name in enumerate(header_row):
        index.setdefault(_norm(name), i)
    pos_dni = index.get(_norm("DNI"))
    if pos_dni is None:
        return None, header_row
    for offset, row in enumerate(rows[1:], start=2):
        if not any(str(c).strip() for c in row):
            continue
        valor = row[pos_dni] if pos_dni < len(row) else ""
        if _solo_digitos(valor) == dni:
            return offset, header_row
    return None, header_row


def actualizar_suscriptor(dni_original, data):
    # Actualiza los datos de un suscriptor identificado por su DNI original.
    dni_original = _solo_digitos(dni_original)
    if not dni_original:
        raise TfeError("DNI original invalido.")

    nombre = _limpiar_texto(data.get("nombre"), 60)
    apellido = _limpiar_texto(data.get("apellido"), 60)
    dni = _solo_digitos(data.get("dni"))
    telefono = _limpiar_texto(data.get("telefono"), 30)
    horario = _limpiar_texto(data.get("horario"), 20).capitalize()
    if horario == "Manana":
        horario = "Mañana"
    if horario == "Ninguno":
        horario = "Ninguno" 
    nacimiento = _fecha_nacimiento_normalizada(
        data.get("nacimiento") or data.get("fecha_nacimiento")
    )

    if len(nombre) < 2:
        raise TfeError("Ingresa tu nombre.")
    if len(apellido) < 2:
        raise TfeError("Ingresa tu apellido.")
    if not (6 <= len(dni) <= 9):
        raise TfeError("El DNI debe tener entre 6 y 9 numeros.")
    if len(_solo_digitos(telefono)) < 6:
        raise TfeError("Ingresa un numero de WhatsApp valido.")
    if horario not in HORARIOS_TRABAJO:
        raise TfeError("Indica si trabajas de manana, de tarde o ninguno.")

    fila, _ = _buscar_fila_suscriptor_por_dni(dni_original)
    if not fila:
        raise TfeError("No encontramos ese suscriptor para actualizar.")

    if dni != dni_original:
        otra_fila, _ = _buscar_fila_suscriptor_por_dni(dni)
        if otra_fila and otra_fila != fila:
            raise TfeError("Ya existe otro suscriptor registrado con ese DNI.")

    _ensure_headers(TAB_SUSCRIPTORES, SUSCRIPTORES_HEADERS)
    _actualizar_celdas(TAB_SUSCRIPTORES, fila, {
        "Nombre": nombre,
        "Apellido": apellido,
        "DNI": dni,
        "Fecha de nacimiento": nacimiento,
        "WhatsApp": telefono,
        "Horario de trabajo": horario,
    })
    _cache_clear(TAB_SUSCRIPTORES)
    return {
        "nombre": nombre,
        "apellido": apellido,
        "dni": dni,
        "telefono": telefono,
        "horario": horario,
        "nacimiento": nacimiento,
        "fecha_nacimiento": nacimiento,
    }


def eliminar_suscriptor(dni):
    # Elimina (borra la fila) de un suscriptor por DNI.
    dni = _solo_digitos(dni)
    fila, _ = _buscar_fila_suscriptor_por_dni(dni)
    if not fila:
        raise TfeError("No encontramos ese suscriptor.")
    gid = _sheet_gid(TAB_SUSCRIPTORES)
    body = {
        "requests": [
            {
                "deleteDimension": {
                    "range": {
                        "sheetId": gid,
                        "dimension": "ROWS",
                        "startIndex": fila - 1,
                        "endIndex": fila,
                    }
                }
            }
        ]
    }
    _request("POST", ":batchUpdate", json=body)
    _cache_clear(TAB_SUSCRIPTORES)
    return {"success": True}


def _cumple_en_anio(nacimiento, anio):
    """Fecha del cumpleaños en un año; el 29/02 pasa al 01/03 si no es bisiesto."""
    try:
        return date(anio, nacimiento.month, nacimiento.day)
    except ValueError:
        return date(anio, 3, 1)


def proximos_cumpleanos(dias=45, use_cache=True):
    """Cumpleaños de suscriptores dentro de los próximos `dias` días.

    Incluye los de hoy (dias=0) y los de la semana (dias<=7). Los datos salen
    de la pestaña Suscriptores, por lo que no hace falta guardar nada extra.
    """
    try:
        limite_dias = max(0, int(dias))
    except (TypeError, ValueError):
        limite_dias = 45

    hoy = _hoy_local()
    limite = hoy + timedelta(days=limite_dias)
    resultado = []

    for sub in listar_suscriptores(use_cache=use_cache):
        nacimiento = _parse_fecha(sub.get("Fecha de nacimiento"))
        if not nacimiento:
            continue

        cumple = _cumple_en_anio(nacimiento, hoy.year)
        if cumple < hoy:
            cumple = _cumple_en_anio(nacimiento, hoy.year + 1)
        if cumple > limite:
            continue

        restantes = (cumple - hoy).days
        resultado.append(
            {
                "nombre": str(sub.get("Nombre", "") or "").strip(),
                "apellido": str(sub.get("Apellido", "") or "").strip(),
                "dni": _solo_digitos(sub.get("DNI")),
                "telefono": str(sub.get("WhatsApp", "") or "").strip(),
                "nacimiento": nacimiento.strftime("%d/%m/%Y"),
                "fecha": cumple.strftime("%d/%m/%Y"),
                "fecha_iso": cumple.isoformat(),
                "dia": cumple.day,
                "mes": cumple.month,
                "dias": restantes,
                "edad": cumple.year - nacimiento.year,
                "es_hoy": restantes == 0,
                "en_semana": restantes <= 7,
            }
        )

    resultado.sort(
        key=lambda c: (c["dias"], _norm(c["nombre"]), _norm(c["apellido"]))
    )
    return resultado


# ==================== RESERVAS ====================


def _validar_reserva(data, permitir_pasado=False):
    fecha_txt = _limpiar_texto(data.get("fecha"), 10)
    hora = _limpiar_texto(data.get("hora"), 5)
    personas_txt = _limpiar_texto(data.get("personas"), 3)
    notas = _limpiar_texto(data.get("notas"), 300)

    try:
        fecha = datetime.strptime(fecha_txt, "%Y-%m-%d").date()
    except ValueError:
        raise TfeError("Elegí una fecha válida para la reserva.")

    hoy = _hoy_local()
    if not permitir_pasado and fecha < hoy:
        raise TfeError("No se puede reservar para una fecha pasada.")
    if fecha > hoy + timedelta(days=365):
        raise TfeError("La fecha de la reserva no puede superar un año desde hoy.")

    if not re.match(r"^\d{2}:\d{2}$", hora):
        raise TfeError("Elegí una hora válida para la reserva.")
    try:
        hh, mm = [int(x) for x in hora.split(":")]
    except ValueError:
        raise TfeError("Elegí una hora válida para la reserva.")
    if hh < 7 or hh > 22 or (hh == 22 and mm > 30) or mm not in (0, 30):
        raise TfeError("El horario disponible es de 07:00 a 22:30, cada 30 minutos.")
    if not permitir_pasado and fecha == hoy and (hh, mm) <= (
        _ahora_local().hour,
        _ahora_local().minute,
    ):
        raise TfeError("Elegí un horario posterior a la hora actual.")

    try:
        personas = int(personas_txt)
    except (TypeError, ValueError):
        raise TfeError("Indicá cuántas personas van a asistir.")
    if not (1 <= personas <= 30):
        raise TfeError("La cantidad de personas debe ser entre 1 y 30.")

    return fecha, hora, personas, notas


def _validar_solicitante(suscriptor):
    """Valida los datos de quien hace la reserva (logueado o invitado)."""
    nombre = _limpiar_texto(suscriptor.get("nombre"), 60)
    apellido = _limpiar_texto(suscriptor.get("apellido"), 60)
    dni = _solo_digitos(suscriptor.get("dni"))
    telefono = _limpiar_texto(suscriptor.get("telefono"), 30)

    if len(nombre) < 2:
        raise TfeError("Ingresá tu nombre.")
    if len(apellido) < 2:
        raise TfeError("Ingresá tu apellido.")
    if not (6 <= len(dni) <= 9):
        raise TfeError("Ingresá un DNI válido (6 a 9 números).")
    if len(_solo_digitos(telefono)) < 6:
        raise TfeError("Ingresá un número de WhatsApp válido.")
    return nombre, apellido, dni, telefono


def _normalizar_estado(value, default="Pendiente"):
    estado = _norm(value)
    if estado in ("confirmada", "confirmado", "confirm"):
        return "Confirmada"
    if estado in ("cancelada", "cancelado", "cancel"):
        return "Cancelado"
    if estado in ("pendiente", "pending"):
        return "Pendiente"
    return default


def crear_reserva(data, solicitante, reservado_por="", estado="Pendiente"):
    nombre, apellido, dni, telefono = _validar_solicitante(solicitante)
    fecha, hora, personas, notas = _validar_reserva(data)
    reservado_por = _limpiar_texto(reservado_por, 120)
    estado = _normalizar_estado(estado)

    # Evita duplicados exactos (misma persona, fecha y hora).
    for reserva in listar_reservas(use_cache=False):
        if (
            _solo_digitos(reserva.get("DNI")) == dni
            and reserva.get("Fecha de la reserva") == fecha.strftime("%d/%m/%Y")
            and reserva.get("Hora de la reserva") == hora
            and _norm(reserva.get("Estado")) != "cancelado"
        ):
            raise TfeError("Ya tenés una reserva para esa fecha y hora.")

    _ensure_headers(TAB_RESERVAS, RESERVAS_HEADERS)
    row = _fila_por_encabezado(
        TAB_RESERVAS,
        RESERVAS_HEADERS,
        [
            _ahora_local().strftime("%d/%m/%Y %H:%M:%S"),
            nombre,
            apellido,
            dni,
            telefono,
            fecha.strftime("%d/%m/%Y"),
            hora,
            personas,
            notas,
            estado,
            "No",
            reservado_por,
        ],
    )
    _append_row(TAB_RESERVAS, row)
    _cache_clear(TAB_RESERVAS)
    logger.info(
        "Reserva registrada: %s %s - %s %s (%s personas)",
        nombre, apellido, fecha, hora, personas,
    )
    return {
        "fecha": fecha.strftime("%d/%m/%Y"),
        "hora": hora,
        "personas": personas,
        "notas": notas,
        "nombre": nombre,
        "apellido": apellido,
        "dni": dni,
        "telefono": telefono,
        "estado": estado,
    }


def listar_reservas(use_cache=True, only_unread=False):
    return _read_table(
        TAB_RESERVAS, RESERVAS_HEADERS, use_cache=use_cache, only_unread=only_unread
    )


def listar_reservas_futuras(dni):
    """Reservas por venir de un suscriptor, ordenadas por fecha y hora."""
    dni = _solo_digitos(dni)
    if not dni:
        return []

    ahora = _ahora_local()
    futuras = []
    for reserva in listar_reservas(use_cache=True):
        if _solo_digitos(reserva.get("DNI")) != dni:
            continue
        if _norm(reserva.get("Estado")) == "cancelado":
            continue

        fecha_txt = str(reserva.get("Fecha de la reserva", "")).strip()
        hora_txt = str(reserva.get("Hora de la reserva", "")).strip()
        try:
            dia = datetime.strptime(fecha_txt, "%d/%m/%Y").date()
            hora = datetime.strptime(hora_txt, "%H:%M").time()
        except ValueError:
            continue

        fecha_hora = datetime.combine(dia, hora)
        if fecha_hora < ahora:
            continue

        futuras.append(
            (
                fecha_hora,
                {
                    "fecha": dia.strftime("%d/%m/%Y"),
                    "fecha_iso": dia.isoformat(),
                    "hora": hora.strftime("%H:%M"),
                    "personas": reserva.get("Cantidad de personas", ""),
                    "notas": reserva.get("Notas", ""),
                    "estado": reserva.get("Estado", "Pendiente") or "Pendiente",
                },
            )
        )

    futuras.sort(key=lambda item: item[0])
    return [reserva for _, reserva in futuras]


def _buscar_reserva(fila):
    try:
        fila = int(fila)
    except (TypeError, ValueError):
        raise TfeError("Reserva inválida.")
    for reserva in listar_reservas(use_cache=False):
        if reserva["_row"] == fila:
            return reserva
    raise TfeError("La reserva ya no existe. Actualizá la lista.")


def _verificar_reserva_esperada(reserva, esperado):
    """Evita editar/borrar otra fila si la planilla cambió de orden."""
    if not esperado:
        return
    mismo_dni = _solo_digitos(reserva.get("DNI")) == _solo_digitos(esperado.get("dni"))
    misma_fecha = (
        str(reserva.get("Fecha de la reserva", "")).strip()
        == str(esperado.get("fecha", "")).strip()
    )
    misma_hora = (
        str(reserva.get("Hora de la reserva", "")).strip()
        == str(esperado.get("hora", "")).strip()
    )
    if not (mismo_dni and misma_fecha and misma_hora):
        raise TfeError(
            "La reserva cambió mientras la editabas. Actualizá la lista e intentá de nuevo."
        )


def crear_reserva_admin(data):
    """Crea una reserva desde el panel administrativo."""
    solicitante = {
        "nombre": data.get("nombre"),
        "apellido": data.get("apellido"),
        "dni": data.get("dni"),
        "telefono": data.get("telefono"),
    }
    reservado_por = _limpiar_texto(data.get("reservado_por"), 120) or "Administración"
    return crear_reserva(
        data,
        solicitante,
        reservado_por=reservado_por,
        estado=data.get("estado", "Pendiente"),
    )


def actualizar_reserva(fila, data, esperado=None):
    """Edita una reserva existente desde el panel administrativo."""
    reserva = _buscar_reserva(fila)
    _verificar_reserva_esperada(reserva, esperado)
    nombre, apellido, dni, telefono = _validar_solicitante(
        {
            "nombre": data.get("nombre"),
            "apellido": data.get("apellido"),
            "dni": data.get("dni"),
            "telefono": data.get("telefono"),
        }
    )
    fecha, hora, personas, notas = _validar_reserva(data, permitir_pasado=True)
    estado = _normalizar_estado(
        data.get("estado", reserva.get("Estado") or "Pendiente")
    )

    for otra in listar_reservas(use_cache=False):
        if otra["_row"] == reserva["_row"]:
            continue
        if (
            _solo_digitos(otra.get("DNI")) == dni
            and otra.get("Fecha de la reserva") == fecha.strftime("%d/%m/%Y")
            and otra.get("Hora de la reserva") == hora
            and _norm(otra.get("Estado")) != "cancelado"
        ):
            raise TfeError("Ese cliente ya tiene una reserva para esa fecha y hora.")

    _actualizar_celdas(
        TAB_RESERVAS,
        reserva["_row"],
        {
            "Nombre": nombre,
            "Apellido": apellido,
            "DNI": dni,
            "WhatsApp": telefono,
            "Fecha de la reserva": fecha.strftime("%d/%m/%Y"),
            "Hora de la reserva": hora,
            "Cantidad de personas": personas,
            "Notas": notas,
            "Estado": estado,
        },
    )
    logger.info(
        "Reserva editada (fila %s): %s %s - %s %s",
        reserva["_row"], nombre, apellido, fecha, hora,
    )
    return {
        "id": reserva["_row"],
        "nombre": nombre,
        "apellido": apellido,
        "dni": dni,
        "telefono": telefono,
        "fecha": fecha.strftime("%d/%m/%Y"),
        "hora": hora,
        "personas": personas,
        "notas": notas,
        "estado": estado,
    }


def cambiar_estado_reserva(fila, estado, esperado=None):
    """Confirma o cancela una reserva sin modificarla."""
    reserva = _buscar_reserva(fila)
    _verificar_reserva_esperada(reserva, esperado)
    estado = _normalizar_estado(estado, reserva.get("Estado") or "Pendiente")
    _actualizar_celdas(TAB_RESERVAS, reserva["_row"], {"Estado": estado})
    logger.info("Reserva fila %s -> estado %s", reserva["_row"], estado)
    return {"id": reserva["_row"], "estado": estado}


def eliminar_reserva(fila, esperado=None):
    """Borra definitivamente la fila de la reserva en la planilla."""
    reserva = _buscar_reserva(fila)
    _verificar_reserva_esperada(reserva, esperado)
    gid = _sheet_gid(TAB_RESERVAS)
    if gid is None:
        raise TfeError("No se encontró la pestaña Reservas en la planilla.")

    _request(
        "POST",
        ":batchUpdate",
        json={
            "requests": [
                {
                    "deleteDimension": {
                        "range": {
                            "sheetId": gid,
                            "dimension": "ROWS",
                            "startIndex": reserva["_row"] - 1,
                            "endIndex": reserva["_row"],
                        }
                    }
                }
            ]
        },
    )
    _cache_clear(TAB_RESERVAS)
    logger.info("Reserva eliminada (fila %s)", reserva["_row"])
    return {"id": reserva["_row"]}


def _columna_leida():
    """Devuelve la letra de la columna 'Leída' (K por defecto)."""
    rows = _values(TAB_RESERVAS, "A1:Z1")
    if rows:
        for i, header in enumerate(rows[0], start=1):
            if _norm(header) == "leida":
                return _col_letter(i)
    return "K"


def marcar_reserva_leida(row):
    try:
        row = int(row)
    except (TypeError, ValueError):
        raise TfeError("Notificación inválida.")
    _update_values("%s!%s%d" % (TAB_RESERVAS, _columna_leida(), row), [["Sí"]])
    _cache_clear(TAB_RESERVAS)


def marcar_todas_las_reservas_leidas():
    columna = _columna_leida()
    data = []
    for reserva in listar_reservas(use_cache=False):
        if not reserva["_leida"]:
            data.append(
                {
                    "range": "%s!%s%d" % (TAB_RESERVAS, columna, reserva["_row"]),
                    "values": [["Sí"]],
                }
            )
    if data:
        _batch_update(data)
        _cache_clear(TAB_RESERVAS)
    return len(data)


def contar_reservas_no_leidas():
    return len(listar_reservas(use_cache=True, only_unread=True))


# ==================== DIAGNÓSTICO ====================


def verificar_conexion():
    """Comprueba credenciales, planilla y pestañas. Devuelve un resumen."""
    meta = _request(
        "GET",
        "",
        params={
            "fields": "properties.title,sheets.properties(title)",
        },
    )
    titulo = meta.get("properties", {}).get("title", "")
    pestanas = [s.get("properties", {}).get("title") for s in meta.get("sheets", [])]
    return {"titulo": titulo, "pestanas": pestanas}
