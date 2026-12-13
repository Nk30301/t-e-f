import json
import logging
import os
import subprocess
import threading
import time
from datetime import datetime

import requests
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

logger = logging.getLogger("tfe.portal_sync")

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_NAME = "TFE_Portal_TimeForEvents"
DATA_FILENAME = "portal_data.json"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
RAW_DATA_URL = (os.environ.get("TFE_PORTAL_DATA_URL") or "https://raw.githubusercontent.com/Nk30301/t-e-f/main/portal_data.json").strip()
RAW_UPLOADS_BASE = (os.environ.get("TFE_PORTAL_UPLOADS_URL") or "https://raw.githubusercontent.com/Nk30301/t-e-f/main/uploads").strip().rstrip("/")

_session = None
_session_lock = threading.Lock()
_folder_id = None
_folder_lock = threading.Lock()

_mem_cache = {"data": None, "ts": 0.0}
_mem_lock = threading.Lock()
_CACHE_TTL = int(os.environ.get("TFE_PORTAL_CACHE_TTL", "60"))


def _credentials():
    raw = (os.environ.get("TFE_CREDENTIALS_JSON") or "").strip()
    path = (os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if not path:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "credentials_tfe.json")
    if raw:
        info = json.loads(raw)
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    if os.path.exists(path):
        return service_account.Credentials.from_service_account_file(path, scopes=SCOPES)
    raise RuntimeError("No hay credenciales de Google (TFE_CREDENTIALS_JSON o credentials_tfe.json)")


def _drive_session():
    global _session
    with _session_lock:
        if _session is None:
            _session = AuthorizedSession(_credentials())
        return _session


def _get_folder_id():
    global _folder_id
    with _folder_lock:
        if _folder_id:
            return _folder_id
        env = (os.environ.get("TFE_DRIVE_FOLDER_ID") or "").strip()
        if env:
            _folder_id = env
            return _folder_id
        s = _drive_session()
        q = "name='%s' and mimeType='application/vnd.google-apps.folder' and trashed=false" % FOLDER_NAME
        r = s.get(DRIVE_API + "/files", params={"q": q, "spaces": "drive", "fields": "files(id,name)", "pageSize": 10}, timeout=20)
        r.raise_for_status()
        files = r.json().get("files", [])
        if files:
            _folder_id = files[0]["id"]
            return _folder_id
        r = s.post(DRIVE_API + "/files", json={"name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"}, params={"fields": "id"}, timeout=20)
        r.raise_for_status()
        _folder_id = r.json()["id"]
        logger.info("Carpeta portal creada en Drive: %s", _folder_id)
        return _folder_id


def _find_file(name, parent_id):
    s = _drive_session()
    safe = name.replace("'", "\\'")
    q = "name='%s' and '%s' in parents and trashed=false" % (safe, parent_id)
    r = s.get(DRIVE_API + "/files", params={"q": q, "spaces": "drive", "fields": "files(id,name,mimeType,modifiedTime,size)", "pageSize": 10}, timeout=20)
    r.raise_for_status()
    files = r.json().get("files", [])
    return files[0] if files else None


def _upload_bytes(name, data, mimetype, parent_id):
    s = _drive_session()
    existing = _find_file(name, parent_id)
    # multipart/related upload
    boundary = "tfe_portal_boundary"
    meta = {"name": name}
    if not existing:
        meta["parents"] = [parent_id]
    body = (
        ("--%s\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n%s\r\n" % (boundary, json.dumps(meta)))
        + ("--%s\r\nContent-Type: %s\r\n\r\n" % (boundary, mimetype))
    ).encode("utf-8") + data + ("\r\n--%s--" % boundary).encode("utf-8")
    headers = {"Content-Type": "multipart/related; boundary=%s" % boundary}
    if existing:
        url = DRIVE_UPLOAD_API + "/files/%s" % existing["id"]
        r = s.patch(url, params={"uploadType": "multipart", "fields": "id"}, data=body, headers=headers, timeout=60)
    else:
        url = DRIVE_UPLOAD_API + "/files"
        r = s.post(url, params={"uploadType": "multipart", "fields": "id"}, data=body, headers=headers, timeout=60)
    r.raise_for_status()
    return r.json()["id"]


def _download_bytes(file_id):
    s = _drive_session()
    r = s.get(DRIVE_API + "/files/%s" % file_id, params={"alt": "media"}, timeout=60)
    r.raise_for_status()
    return r.content


def upload_json(name, obj, parent_id=None):
    parent_id = parent_id or _get_folder_id()
    payload = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _upload_bytes(name, payload, "application/json", parent_id)


def download_json(name, parent_id=None):
    parent_id = parent_id or _get_folder_id()
    f = _find_file(name, parent_id)
    if not f:
        return None
    raw = _download_bytes(f["id"])
    return json.loads(raw.decode("utf-8"))


def upload_image_file(local_path, filename, parent_id=None):
    parent_id = parent_id or _get_folder_id()
    if not os.path.exists(local_path):
        return None
    ext = os.path.splitext(filename)[1].lower()
    mime = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
        ".svg": "image/svg+xml", ".ico": "image/x-icon", ".tiff": "image/tiff",
    }.get(ext, "application/octet-stream")
    with open(local_path, "rb") as fh:
        data = fh.read()
    return _upload_bytes(filename, data, mime, parent_id)


def download_image_file(filename, dest_path, parent_id=None):
    parent_id = parent_id or _get_folder_id()
    f = _find_file(filename, parent_id)
    if not f:
        return False
    data = _download_bytes(f["id"])
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    tmp = dest_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, dest_path)
    return True


def _build_portal_data(app, upload_folder):
    from app import Sucursal, CategoriaProducto, Producto, agrupar_horarios
    sucursal = Sucursal.query.first()
    horarios_agrupados = []
    if sucursal and sucursal.horarios:
        try:
            horarios_agrupados = agrupar_horarios(json.loads(sucursal.horarios))
        except Exception:
            horarios_agrupados = []

    categorias = []
    suc_id = sucursal.id if sucursal else 1
    cats = CategoriaProducto.query.filter_by(sucursal_id=suc_id, activa=True).order_by(CategoriaProducto.orden).all()
    for cat in cats:
        productos = Producto.query.filter_by(categoria_id=cat.id, activo=True).all()
        categorias.append({
            "id": cat.id,
            "nombre": cat.nombre,
            "productos": [
                {
                    "id": p.id,
                    "nombre": p.nombre,
                    "descripcion": p.descripcion or "",
                    "precio": p.precio,
                    "imagen": p.imagen or "",
                }
                for p in productos
            ],
        })

    redes = {}
    if sucursal and sucursal.redes_sociales:
        try:
            redes = json.loads(sucursal.redes_sociales)
        except Exception:
            redes = {}

    suc_data = None
    if sucursal:
        suc_data = {
            "nombre": sucursal.nombre or "",
            "direccion": sucursal.direccion or "",
            "telefono": sucursal.telefono or "",
            "email": sucursal.email or "",
            "logo": sucursal.logo or "",
            "resena": sucursal.resena or "",
            "horarios": sucursal.horarios or "{}",
            "horario_apertura": sucursal.horario_apertura or "08:00",
            "horario_cierre": sucursal.horario_cierre or "22:00",
            "redes_sociales": redes,
            "mostrar_facebook": bool(getattr(sucursal, "mostrar_facebook", True)),
            "mostrar_instagram": bool(getattr(sucursal, "mostrar_instagram", True)),
            "mostrar_twitter": bool(getattr(sucursal, "mostrar_twitter", True)),
            "mostrar_email": bool(getattr(sucursal, "mostrar_email", True)),
        }

    imagenes = []
    if suc_data and suc_data.get("logo"):
        imagenes.append(suc_data["logo"])
    for cat in categorias:
        for p in cat["productos"]:
            if p.get("imagen"):
                imagenes.append(p["imagen"])
    seen = set()
    imagenes_unicas = []
    for img in imagenes:
        if img and img not in seen:
            seen.add(img)
            imagenes_unicas.append(img)

    return {
        "version": 1,
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "sucursal": suc_data,
        "horarios_agrupados": horarios_agrupados,
        "menu": categorias,
        "imagenes": imagenes_unicas,
    }


def _write_local_json(data, base_dir):
    path = os.path.join(base_dir, DATA_FILENAME)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    return path


def _git_exe():
    import shutil
    g = shutil.which("git")
    if g:
        return g
    for cand in [r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files (x86)\Git\cmd\git.exe"]:
        if os.path.exists(cand):
            return cand
    return "git"


def _git_push_portal_data(base_dir, imagenes):
    """Commit + push del portal_data.json (e imagenes nuevas) al repo. Best-effort."""
    git = _git_exe()
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    def run(*args):
        return subprocess.run(args, cwd=base_dir, capture_output=True, text=True, timeout=60, env=env)
    # agregar json e imagenes referenciadas
    paths = [DATA_FILENAME]
    for img in imagenes or []:
        p = os.path.join("uploads", os.path.basename(img))
        if os.path.exists(os.path.join(base_dir, p)):
            paths.append(p)
    run(git, "add", "--", *paths)
    # commit solo si hay cambios
    status = run(git, "status", "--porcelain", "--", *paths)
    if not status.stdout.strip():
        return False
    msg = "portal: sync carta " + datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S") + "Z"
    c = run(git, "commit", "-m", msg, "--", *paths)
    if c.returncode != 0:
        logger.warning("git commit portal sync fallo: %s", (c.stdout + c.stderr)[-400:])
        return False
    p = run(git, "push")
    if p.returncode != 0:
        logger.warning("git push portal sync fallo: %s", (p.stdout + p.stderr)[-400:])
        return False
    return True


def export_portal_data(app, upload_folder):
    """Exporta carta+sucursal+imagenes. Guarda JSON local, intenta Drive y opcionalmente git push."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    with app.app_context():
        data = _build_portal_data(app, upload_folder)
    # siempre guardar copia local (sirve como respaldo y como fuente para git/portal)
    try:
        _write_local_json(data, base_dir)
    except Exception as e:
        logger.warning("No se pudo escribir portal_data.json local: %s", e)

    # Intentar Drive (si está configurado/compartido). No es fatal si falla.
    drive_ok = False
    try:
        folder_id = _get_folder_id()
        for img in data.get("imagenes", []):
            local = os.path.join(upload_folder, img)
            if os.path.exists(local):
                try:
                    upload_image_file(local, img, folder_id)
                except Exception as e:
                    logger.warning("No se pudo subir imagen %s a Drive: %s", img, e)
        upload_json(DATA_FILENAME, data, folder_id)
        drive_ok = True
    except Exception as e:
        logger.warning("Sync Drive omitido/falló: %s", e)

    # Opcional: git push automático (para que Render lea desde GitHub raw sin redeploy)
    git_ok = False
    if (os.environ.get("TFE_PORTAL_GIT_SYNC") or "1").strip().lower() in ("1", "true", "yes"):
        try:
            git_ok = _git_push_portal_data(base_dir, data.get("imagenes", []))
        except Exception as e:
            logger.warning("Git sync portal omitido: %s", e)

    with _mem_lock:
        _mem_cache["data"] = data
        _mem_cache["ts"] = time.time()
    logger.info("Portal exportado: cats=%s imgs=%s drive=%s git=%s", len(data.get("menu", [])), len(data.get("imagenes", [])), drive_ok, git_ok)
    return data


def _load_local_json(base_dir):
    path = os.path.join(base_dir, DATA_FILENAME)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return None
    return None


def _load_raw_json():
    url = (os.environ.get("TFE_PORTAL_DATA_URL") or RAW_DATA_URL).strip()
    if not url:
        return None
    r = requests.get(url, timeout=20)
    if r.status_code == 200:
        return r.json()
    return None


def load_portal_data(force=False):
    now = time.time()
    with _mem_lock:
        if not force and _mem_cache["data"] is not None and (now - _mem_cache["ts"]) < _CACHE_TTL:
            return _mem_cache["data"]
    data = None
    # 1) Drive (si está disponible)
    try:
        data = download_json(DATA_FILENAME)
    except Exception as e:
        logger.warning("No se pudo cargar portal_data desde Drive: %s", e)
        data = None
    # 2) URL raw (GitHub) - funciona sin credenciales y sin cuota Drive
    if data is None:
        try:
            data = _load_raw_json()
        except Exception as e:
            logger.warning("No se pudo cargar portal_data desde URL raw: %s", e)
            data = None
    # 3) archivo local (deployado junto al codigo)
    if data is None:
        try:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            data = _load_local_json(base_dir)
        except Exception:
            data = None
    if data is not None:
        with _mem_lock:
            _mem_cache["data"] = data
            _mem_cache["ts"] = time.time()
        return data
    with _mem_lock:
        return _mem_cache["data"]


def ensure_local_image(filename, upload_folder):
    if not filename:
        return False
    safe = os.path.basename(filename)
    dest = os.path.join(upload_folder, safe)
    if os.path.exists(dest):
        return True
    # 1) intentar Drive
    try:
        if download_image_file(safe, dest):
            return True
    except Exception as e:
        logger.warning("No se pudo descargar imagen %s desde Drive: %s", safe, e)
    # 2) intentar URL raw (GitHub) - funciona sin cuota Drive
    try:
        base = (os.environ.get("TFE_PORTAL_UPLOADS_URL") or RAW_UPLOADS_BASE).strip().rstrip("/")
        if base:
            r = requests.get(base + "/" + safe, timeout=20)
            if r.status_code == 200 and r.content:
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                tmp = dest + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(r.content)
                os.replace(tmp, dest)
                return True
    except Exception as e:
        logger.warning("No se pudo descargar imagen %s desde URL raw: %s", safe, e)
    return False


def ensure_portal_images(data, upload_folder):
    if not data:
        return
    for img in data.get("imagenes", []):
        ensure_local_image(img, upload_folder)
