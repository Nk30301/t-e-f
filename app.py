import os
import json
from html import escape as html_escape
import uuid
import qrcode
import io
import base64
import socket
import threading
import time
from datetime import datetime, date, timedelta
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for, flash,
                   session, jsonify, send_file, abort, make_response)
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib import colors
from reportlab.lib.units import cm, mm
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_CENTER, TA_LEFT

app = Flask(__name__)
app.config['SECRET_KEY'] = 'time-for-events-secret-key-2026'
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///cafeteria.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp', 'svg', 'ico', 'tiff'}

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import text
db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    from werkzeug.utils import secure_filename
    safe = secure_filename(filename)
    path = os.path.join(app.config['UPLOAD_FOLDER'], safe)
    if os.path.exists(path):
        return send_file(path)
    # En modo portal (o si falta el archivo local) intentar bajarlo desde Drive
    try:
        import portal_sync
        if portal_sync.ensure_local_image(safe, app.config['UPLOAD_FOLDER']) and os.path.exists(path):
            return send_file(path)
    except Exception:
        pass
    abort(404)

@app.template_filter('loads')
def loads_filter(s):
    try:
        if s is None:
            return {}
        if isinstance(s, (list, dict)):
            return s
        return json.loads(s) if s else {}
    except:
        return {}

@app.template_filter('fromjson')
def fromjson_filter(s):
    try:
        if s is None:
            return []
        if isinstance(s, list):
            return s
        return json.loads(s) if s else []
    except:
        return []

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def save_upload(file):
    if file and file.filename and '.' in file.filename:
        ext = file.filename.rsplit('.', 1)[1].lower()
        filename = f"{uuid.uuid4().hex}.{ext}"
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        return filename
    return None

# ==================== MODELOS ====================

class Sucursal(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    nombre = db.Column(db.String(200), nullable=False)
    direccion = db.Column(db.String(500))
    telefono = db.Column(db.String(50))
    email = db.Column(db.String(200))
    logo = db.Column(db.String(500))
    redes_sociales = db.Column(db.Text, default='{}')
    horario_apertura = db.Column(db.String(10), default='08:00')
    horario_cierre = db.Column(db.String(10), default='22:00')
    facebook = db.Column(db.String(200), default='')
    instagram = db.Column(db.String(200), default='')
    resena = db.Column(db.Text, default='')
    horarios = db.Column(db.Text, default='{}')
    mostrar_email = db.Column(db.Boolean, default=True)
    mostrar_redes = db.Column(db.Boolean, default=True)
    mostrar_facebook = db.Column(db.Boolean, default=True)
    mostrar_instagram = db.Column(db.Boolean, default=True)
    mostrar_twitter = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Usuario(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(100), unique=True, nullable=False)
    password_hash = db.Column(db.String(500), nullable=False)
    rol = db.Column(db.String(20), nullable=False, default='empleado')
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    must_change_password = db.Column(db.Boolean, default=False)
    activo = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    empleado = db.relationship('Empleado', backref='usuario', uselist=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

class Empleado(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'))
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    apellido = db.Column(db.String(200), nullable=False)
    dni = db.Column(db.String(20), unique=True)
    fecha_nacimiento = db.Column(db.Date)
    telefono = db.Column(db.String(50))
    telefono_emergencia = db.Column(db.String(50))
    cargo = db.Column(db.String(100))
    legajo = db.Column(db.String(50))
    foto = db.Column(db.String(500))
    fecha_ingreso = db.Column(db.Date, default=date.today)
    activo = db.Column(db.Boolean, default=True)

class Asistencia(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'), nullable=False)
    fecha = db.Column(db.Date, nullable=False, default=date.today)
    hora_entrada = db.Column(db.DateTime)
    hora_salida = db.Column(db.DateTime)
    estado = db.Column(db.String(20), default='presente')

class Mesa(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    numero = db.Column(db.Integer, nullable=False)
    nombre = db.Column(db.String(50))
    capacidad = db.Column(db.Integer, default=4)
    sillas = db.Column(db.Text, default='[]')
    pos_x = db.Column(db.Float, default=0)
    pos_y = db.Column(db.Float, default=0)
    ancho = db.Column(db.Float, default=100)
    alto = db.Column(db.Float, default=100)
    forma = db.Column(db.String(20), default='rectangular')
    forma_data = db.Column(db.Text, default='')
    rotacion = db.Column(db.Float, default=0)
    activa = db.Column(db.Boolean, default=True)
    ocupada = db.Column(db.Boolean, default=False)
    mesas_unidas = db.Column(db.Text, default='[]')

class Pedido(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    mesa_id = db.Column(db.Integer, db.ForeignKey('mesa.id'))
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'))
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    fecha = db.Column(db.DateTime, default=datetime.utcnow)
    estado = db.Column(db.String(20), default='abierto')
    total = db.Column(db.Float, default=0)
    notas = db.Column(db.Text)
    cerrado = db.Column(db.Boolean, default=False)
    entregado = db.Column(db.Boolean, default=False)
    fecha_entrega = db.Column(db.DateTime)
    mesa = db.relationship('Mesa', backref='pedidos')
    empleado = db.relationship('Empleado', backref='pedidos')
    items = db.relationship('PedidoItem', backref='pedido', lazy=True)

class PedidoItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pedido_id = db.Column(db.Integer, db.ForeignKey('pedido.id'))
    producto_id = db.Column(db.Integer, db.ForeignKey('producto.id'))
    silla = db.Column(db.String(10))
    cantidad = db.Column(db.Integer, default=1)
    precio_unitario = db.Column(db.Float, default=0)
    subtotal = db.Column(db.Float, default=0)
    notas = db.Column(db.Text)
    estado = db.Column(db.String(20), default='pendiente')
    cocina_estado = db.Column(db.String(20), default='pendiente')
    producto = db.relationship('Producto', backref='pedido_items')

class CategoriaProducto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    orden = db.Column(db.Integer, default=0)
    activa = db.Column(db.Boolean, default=True)
    productos = db.relationship('Producto', backref='categoria', lazy=True)

class Producto(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    categoria_id = db.Column(db.Integer, db.ForeignKey('categoria_producto.id'))
    nombre = db.Column(db.String(200), nullable=False)
    descripcion = db.Column(db.Text)
    precio = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Float, default=0)
    unidad_medida = db.Column(db.String(20), default='unidad')
    imagen = db.Column(db.String(500))
    activo = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class ProductoStock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    descripcion = db.Column(db.Text)
    cantidad = db.Column(db.Float, default=0)
    unidad_medida = db.Column(db.String(50), default='unidad')

class ProductoEstablecimiento(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    categoria = db.Column(db.String(100))
    serie = db.Column(db.String(200))
    cantidad = db.Column(db.Float, default=1)
    descripcion = db.Column(db.Text)

class Proveedor(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    razon_social = db.Column(db.String(200))
    cuit = db.Column(db.String(20))
    email = db.Column(db.String(200))
    telefono = db.Column(db.String(50))
    direccion = db.Column(db.String(500))
    contacto = db.Column(db.String(200))
    notas = db.Column(db.Text)
    activo = db.Column(db.Boolean, default=True)

class Movimiento(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    tipo = db.Column(db.String(20), nullable=False)  # ingreso / egreso
    categoria = db.Column(db.String(50))
    monto = db.Column(db.Float, nullable=False)
    descripcion = db.Column(db.Text)
    proveedor_id = db.Column(db.Integer, db.ForeignKey('proveedor.id'))
    fecha = db.Column(db.DateTime, default=datetime.now)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'))
    medio_pago = db.Column(db.String(30), default='efectivo')
    comprobante = db.Column(db.String(120), default='')
    pedido_id = db.Column(db.Integer, db.ForeignKey('pedido.id'))
    anulado = db.Column(db.Boolean, default=False)
    anulado_motivo = db.Column(db.String(255), default='')
    proveedor = db.relationship('Proveedor', backref='movimientos')
    usuario = db.relationship('Usuario', foreign_keys=[usuario_id])
    pedido = db.relationship('Pedido', foreign_keys=[pedido_id])

class Grupo(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(100), nullable=False, unique=True)

class ContactoAgenda(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    telefono = db.Column(db.String(50))
    email = db.Column(db.String(200))
    grupo_id = db.Column(db.Integer, db.ForeignKey('grupo.id'))
    notas = db.Column(db.Text)
    grupo = db.relationship('Grupo', backref='contactos')

class EventoMesa(db.Model):
    """Bitácora de lo que pasa en mesas y cocina (se conserva solo hoy y ayer)."""
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    mesa_id = db.Column(db.Integer, db.ForeignKey('mesa.id'))
    mesa_nombre = db.Column(db.String(100))
    fecha = db.Column(db.Date, index=True)
    hora = db.Column(db.DateTime)
    tipo = db.Column(db.String(30))
    silla = db.Column(db.String(10))
    detalle = db.Column(db.Text)
    colaborador = db.Column(db.String(150))

class Reserva(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sucursal_id = db.Column(db.Integer, db.ForeignKey('sucursal.id'))
    nombre = db.Column(db.String(200), nullable=False)
    apellido = db.Column(db.String(200), nullable=False)
    dni = db.Column(db.String(20))
    telefono = db.Column(db.String(50))
    fecha = db.Column(db.Date, nullable=False)
    hora = db.Column(db.String(10), nullable=False)
    cantidad_personas = db.Column(db.Integer, nullable=False)
    estado = db.Column(db.String(20), default='pendiente')
    notas = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class Notificacion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    usuario_id = db.Column(db.Integer, db.ForeignKey('usuario.id'))
    titulo = db.Column(db.String(200))
    mensaje = db.Column(db.Text)
    leida = db.Column(db.Boolean, default=False)
    tipo = db.Column(db.String(50))
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

class ActividadEmpleado(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    empleado_id = db.Column(db.Integer, db.ForeignKey('empleado.id'))
    accion = db.Column(db.String(200))
    detalles = db.Column(db.Text)
    fecha = db.Column(db.DateTime, default=datetime.utcnow)

# ==================== LOGIN MANAGER ====================

@login_manager.user_loader
def load_user(user_id):
    return db.session.get(Usuario, int(user_id))

# ==================== CONTEXT PROCESSORS ====================

@app.context_processor
def inject_globals():
    sucursal = Sucursal.query.first()
    if current_user.is_authenticated:
        notifs = Notificacion.query.filter_by(usuario_id=current_user.id, leida=False).order_by(Notificacion.created_at.desc()).limit(20).all()
        return dict(notificaciones=notifs, total_no_leidas=len(notifs), sucursal=sucursal)
    return dict(notificaciones=[], total_no_leidas=0, sucursal=sucursal)

# ==================== RUTAS AUTH ====================

@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        if current_user.rol == 'admin':
            return redirect(url_for('dashboard'))
        return redirect(url_for('seleccionar_rol'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '')
        user = Usuario.query.filter_by(username=username, activo=True).first()

        if user and user.check_password(password):
            login_user(user)
            if user.must_change_password:
                flash('Debe cambiar su contraseña.', 'warning')
                return redirect(url_for('cambiar_password'))
            if user.rol == 'admin':
                return redirect(url_for('dashboard'))
            return redirect(url_for('seleccionar_rol'))

        flash('Usuario o contraseña incorrectos.', 'danger')

    return render_template('login.html')

@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('login'))

@app.route('/cambiar-password', methods=['GET', 'POST'])
@login_required
def cambiar_password():
    if request.method == 'POST':
        nueva = request.form.get('nueva_password', '')
        confirmar = request.form.get('confirmar_password', '')
        if len(nueva) < 6:
            flash('La contraseña debe tener al menos 6 caracteres.', 'danger')
        elif nueva != confirmar:
            flash('Las contraseñas no coinciden.', 'danger')
        else:
            current_user.set_password(nueva)
            current_user.must_change_password = False
            db.session.commit()
            flash('Contraseña actualizada.', 'success')
            if current_user.rol == 'admin':
                return redirect(url_for('dashboard'))
            return redirect(url_for('seleccionar_rol'))
    return render_template('cambiar_password.html')

# ==================== DASHBOARD ====================

@app.route('/')
def index():
    if current_user.is_authenticated:
        if current_user.rol == 'admin':
            return redirect(url_for('dashboard'))
        return redirect(url_for('negocio_ahora'))
    if PORTAL_MODE:
        return redirect(url_for('portal_clientes'))
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    if current_user.rol != 'admin':
        return redirect(url_for('negocio_ahora'))

    hoy = date.today()
    inicio_mes = hoy.replace(day=1)

    ingresos_hoy = db.session.query(db.func.sum(Movimiento.monto)).filter(
        Movimiento.tipo == 'ingreso',
        db.func.date(Movimiento.fecha) == hoy
    ).scalar() or 0

    egresos_hoy = db.session.query(db.func.sum(Movimiento.monto)).filter(
        Movimiento.tipo == 'egreso',
        db.func.date(Movimiento.fecha) == hoy
    ).scalar() or 0

    ingresos_mes = db.session.query(db.func.sum(Movimiento.monto)).filter(
        Movimiento.tipo == 'ingreso',
        db.func.date(Movimiento.fecha) >= inicio_mes
    ).scalar() or 0

    egresos_mes = db.session.query(db.func.sum(Movimiento.monto)).filter(
        Movimiento.tipo == 'egreso',
        db.func.date(Movimiento.fecha) >= inicio_mes
    ).scalar() or 0

    ganancia_hoy = ingresos_hoy - egresos_hoy
    ganancia_mes = ingresos_mes - egresos_mes

    total_mesas = Mesa.query.filter_by(activa=True).count()
    mesas_ocupadas = Mesa.query.filter_by(activa=True, ocupada=True).count()
    ocupacion = round((mesas_ocupadas / total_mesas * 100) if total_mesas > 0 else 0)

    pedidos_abiertos = Pedido.query.filter_by(estado='abierto').count()
    pedidos_hoy = Pedido.query.filter(db.func.date(Pedido.fecha) == hoy).count()

    reservas_hoy = Reserva.query.filter_by(fecha=hoy, estado='pendiente').all()

    empleados_activos = Empleado.query.filter_by(activo=True).count()

    graph_data_ventas = []
    for i in range(30, -1, -1):
        d = hoy - timedelta(days=i)
        total = db.session.query(db.func.sum(Movimiento.monto)).filter(
            Movimiento.tipo == 'ingreso',
            db.func.date(Movimiento.fecha) == d
        ).scalar() or 0
        graph_data_ventas.append({'fecha': d.strftime('%d/%m'), 'total': total})

    return render_template('dashboard.html',
                           ingresos_hoy=ingresos_hoy, egresos_hoy=egresos_hoy,
                           ganancia_hoy=ganancia_hoy, ganancia_mes=ganancia_mes,
                           ingresos_mes=ingresos_mes, egresos_mes=egresos_mes,
                           ocupacion=ocupacion, mesas_ocupadas=mesas_ocupadas,
                           total_mesas=total_mesas, pedidos_abiertos=pedidos_abiertos,
                           pedidos_hoy=pedidos_hoy, reservas_hoy=reservas_hoy,
                           empleados_activos=empleados_activos,
                           graph_data=graph_data_ventas)

@app.route('/mi-asistencia')
@login_required
def mi_asistencia():
    return render_template('mi_asistencia.html')

@app.route('/seleccionar-rol')
@login_required
def seleccionar_rol():
    return render_template('seleccionar_rol.html')

@app.route('/cocina')
@login_required
def cocina():
    return render_template('cocina.html')

@app.route('/cerradas')
@login_required
def cerradas():
    return render_template('cerradas.html', es_admin=current_user.rol == 'admin')

# ==================== NEGOCIO AHORA ====================

def _nombre_mesa(mesa):
    if not mesa:
        return 'Mesa'
    return mesa.nombre if mesa.nombre else f'Mesa {mesa.numero}'

def registrar_evento_mesa(mesa, tipo, detalle, silla=None, sucursal_id=None):
    """Suma un evento a la bitácora de mesas/cocina del día.

    Solo se conservan los eventos de hoy y ayer; lo más viejo se limpia
    para que la bitácora no crezca sin límite.
    """
    try:
        ahora = datetime.now()
        colaborador = None
        empleado = getattr(current_user, 'empleado', None)
        if empleado:
            colaborador = f"{empleado.nombre} {empleado.apellido}".strip()
        elif getattr(current_user, 'username', None):
            colaborador = current_user.username
        db.session.add(EventoMesa(
            sucursal_id=sucursal_id or getattr(current_user, 'sucursal_id', None) or 1,
            mesa_id=mesa.id if mesa else None,
            mesa_nombre=_nombre_mesa(mesa),
            fecha=ahora.date(),
            hora=ahora,
            tipo=tipo,
            silla=silla,
            detalle=detalle,
            colaborador=colaborador,
        ))
        ayer = (ahora - timedelta(days=1)).date()
        EventoMesa.query.filter(EventoMesa.fecha < ayer).delete(synchronize_session=False)
    except Exception as e:
        print(f'WARNING: no se pudo registrar evento de mesa: {e}')

@app.route('/negocio-ahora')
@login_required
def negocio_ahora():
    sucursal_id = current_user.sucursal_id or 1
    mesas = Mesa.query.filter_by(sucursal_id=sucursal_id, activa=True).all()
    
    mesas_data = []
    for mesa in mesas:
        pedido = Pedido.query.filter_by(mesa_id=mesa.id, estado='abierto').first()
        empleado_nombre = None
        empleado_id = None
        total = 0
        items_count = 0
        if pedido:
            if pedido.empleado:
                empleado_nombre = f"{pedido.empleado.nombre} {pedido.empleado.apellido}"
                empleado_id = pedido.empleado.id
            total = pedido.total or 0
            items_count = PedidoItem.query.filter_by(pedido_id=pedido.id).count()
        
        sillas_list = json.loads(mesa.sillas) if mesa.sillas else []
        
        mesas_data.append({
            'id': mesa.id,
            'numero': mesa.numero,
            'nombre': mesa.nombre or f'Mesa {mesa.numero}',
            'capacidad': mesa.capacidad,
            'ocupada': mesa.ocupada,
            'pos_x': mesa.pos_x,
            'pos_y': mesa.pos_y,
            'ancho': mesa.ancho or 100,
            'alto': mesa.alto or 70,
            'forma': mesa.forma or 'rectangular',
            'forma_data': mesa.forma_data or '',
            'rotacion': mesa.rotacion or 0,
            'sillas': sillas_list,
            'pedido_id': pedido.id if pedido else None,
            'empleado_nombre': empleado_nombre,
            'empleado_id': empleado_id,
            'total': total,
            'items_count': items_count
        })

    total_mesas = len(mesas)
    mesas_ocupadas = sum(1 for m in mesas if m.ocupada)
    ocupacion = round((mesas_ocupadas / total_mesas * 100) if total_mesas > 0 else 0)

    return render_template('negocio_ahora.html', mesas_data=mesas_data,
                           ocupacion=ocupacion, total_mesas=total_mesas,
                           mesas_ocupadas=mesas_ocupadas)

@app.route('/api/mesa/<int:mesa_id>/toggle-ocupada', methods=['POST'])
@login_required
def toggle_mesa_ocupada(mesa_id):
    mesa = db.session.get(Mesa, mesa_id)
    if mesa:
        mesa.ocupada = not mesa.ocupada
        cerro_pedido = False
        if not mesa.ocupada:
            pedido = Pedido.query.filter_by(mesa_id=mesa_id, estado='abierto').first()
            if pedido:
                pedido.estado = 'cerrado'
                pedido.cerrado = True
                pedido.total = db.session.query(db.func.sum(PedidoItem.subtotal)).filter_by(pedido_id=pedido.id).scalar() or 0
                cerro_pedido = True
        if mesa.ocupada:
            registrar_evento_mesa(mesa, 'mesa_ocupada', 'Mesa marcada como ocupada')
        else:
            registrar_evento_mesa(mesa, 'mesa_libre',
                                  'Mesa liberada · pedido cerrado' if cerro_pedido else 'Mesa liberada')
        db.session.commit()
        return jsonify({'success': True, 'ocupada': mesa.ocupada})
    return jsonify({'success': False}), 404

@app.route('/api/mesa/<int:mesa_id>/pedido', methods=['GET'])
@login_required
def get_pedido_mesa(mesa_id):
    pedido = Pedido.query.filter_by(mesa_id=mesa_id, estado='abierto').first()
    if not pedido:
        return jsonify({'pedido': None, 'items': []})
    items = PedidoItem.query.filter_by(pedido_id=pedido.id).all()
    empleado_nombre = None
    if pedido.empleado:
        empleado_nombre = f"{pedido.empleado.nombre} {pedido.empleado.apellido}"
    return jsonify({
        'pedido': {
            'id': pedido.id, 'total': pedido.total,
            'fecha': pedido.fecha.strftime('%d/%m %H:%M'),
            'notas': pedido.notas,
            'empleado_nombre': empleado_nombre,
            'entregado': pedido.entregado
        },
        'items': [{
            'id': i.id, 'producto': i.producto.nombre if i.producto else '',
            'silla': i.silla, 'cantidad': i.cantidad,
            'precio': i.precio_unitario, 'subtotal': i.subtotal,
            'notas': i.notas, 'estado': i.estado,
            'cocina_estado': i.cocina_estado
        } for i in items]
    })

@app.route('/api/pedido/agregar-item', methods=['POST'])
@login_required
def agregar_item_pedido():
    data = request.json
    mesa_id = data.get('mesa_id')
    producto_id = data.get('producto_id')
    silla = data.get('silla', 'A')
    cantidad = data.get('cantidad', 1)
    notas = data.get('notas', '')

    producto = db.session.get(Producto, producto_id)
    if not producto:
        return jsonify({'success': False, 'error': 'Producto no encontrado'})

    pedido = Pedido.query.filter_by(mesa_id=mesa_id, estado='abierto').first()
    if not pedido:
        pedido = Pedido(mesa_id=mesa_id, empleado_id=current_user.empleado.id if current_user.empleado else None,
                        sucursal_id=current_user.sucursal_id or 1)
        db.session.add(pedido)
        db.session.flush()
        mesa = db.session.get(Mesa, mesa_id)
        if mesa:
            mesa.ocupada = True

    item = PedidoItem(
        pedido_id=pedido.id, producto_id=producto_id, silla=silla,
        cantidad=cantidad, precio_unitario=producto.precio,
        subtotal=producto.precio * cantidad, notas=notas
    )
    db.session.add(item)
    pedido.total = db.session.query(db.func.sum(PedidoItem.subtotal)).filter_by(pedido_id=pedido.id).scalar() or 0

    if current_user.empleado:
        act = ActividadEmpleado(empleado_id=current_user.empleado.id,
                                accion=f"Agregó {producto.nombre} a Mesa {mesa_id}",
                                detalles=f"Silla {silla}, Cant: {cantidad}")
        db.session.add(act)

    notas_txt = f" · 📝 {notas}" if notas else ''
    registrar_evento_mesa(
        db.session.get(Mesa, mesa_id) if mesa_id else None,
        'item_agregado',
        f"{cantidad}x {producto.nombre} — ${item.subtotal:,.0f}".replace(',', '.') + notas_txt,
        silla=silla,
    )

    db.session.commit()
    return jsonify({'success': True, 'pedido_id': pedido.id})

@app.route('/api/mesas/status')
@login_required
def get_mesas_status():
    sucursal_id = current_user.sucursal_id or 1
    mesas = Mesa.query.filter_by(sucursal_id=sucursal_id, activa=True).all()
    result = []
    for mesa in mesas:
        pedido = Pedido.query.filter_by(mesa_id=mesa.id, estado='abierto').first()
        empleado_nombre = None
        total = 0
        items_count = 0
        cocina_pendientes = 0
        cocina_listos = 0
        todos_listos = False
        if pedido:
            if pedido.empleado:
                empleado_nombre = f"{pedido.empleado.nombre} {pedido.empleado.apellido}"
            total = pedido.total or 0
            items = PedidoItem.query.filter_by(pedido_id=pedido.id).all()
            items_count = len(items)
            cocina_pendientes = sum(1 for i in items if i.cocina_estado != 'listo')
            cocina_listos = sum(1 for i in items if i.cocina_estado == 'listo')
            if items_count > 0 and cocina_pendientes == 0:
                todos_listos = True
        result.append({
            'id': mesa.id,
            'ocupada': mesa.ocupada,
            'pedido_id': pedido.id if pedido else None,
            'empleado_nombre': empleado_nombre,
            'total': total,
            'items_count': items_count,
            'cocina_pendientes': cocina_pendientes,
            'cocina_listos': cocina_listos,
            'todos_listos': todos_listos,
            'entregado': pedido.entregado if pedido else False,
            'forma': mesa.forma or 'rectangular',
            'forma_data': mesa.forma_data or '',
            'ancho': mesa.ancho,
            'alto': mesa.alto,
            'rotacion': mesa.rotacion or 0,
        })
    return jsonify(result)

@app.route('/api/mesas/cerradas')
@login_required
def mesas_cerradas():
    sucursal_id = current_user.sucursal_id or 1
    empleado_id = current_user.empleado.id if current_user.empleado else None
    is_admin = current_user.rol == 'admin'
    query = Pedido.query.filter_by(sucursal_id=sucursal_id, estado='cerrado')
    if not is_admin and empleado_id:
        query = query.filter_by(empleado_id=empleado_id)
    fecha_param = request.args.get('fecha')
    if fecha_param and is_admin:
        from datetime import datetime as dt
        query = query.filter(db.func.date(Pedido.fecha) == fecha_param)
    if not is_admin and not fecha_param:
        hoy = datetime.utcnow().date()
        query = query.filter(db.func.date(Pedido.fecha) == hoy)
    query = query.order_by(Pedido.fecha.desc())
    pedidos = query.all()
    result = []
    for pedido in pedidos:
        mesa = db.session.get(Mesa, pedido.mesa_id)
        items = PedidoItem.query.filter_by(pedido_id=pedido.id).all()
        empleado_info = None
        if pedido.empleado:
            empleado_info = f"{pedido.empleado.nombre} {pedido.empleado.apellido}"
        result.append({
            'mesa_numero': mesa.numero if mesa else '?',
            'mesa_nombre': mesa.nombre if mesa and mesa.nombre else ('Mesa ' + str(mesa.numero) if mesa else '?'),
            'fecha': pedido.fecha.strftime('%d/%m/%Y %H:%M') if pedido.fecha else '',
            'total': pedido.total or 0,
            'items_count': len(items),
            'empleado': empleado_info,
            'items': [{
                'producto': i.producto.nombre if i.producto else '',
                'cantidad': i.cantidad,
                'subtotal': i.subtotal,
                'silla': i.silla
            } for i in items]
        })
    return jsonify(result)

@app.route('/api/negocio-ahora/ultimos-cierres')
@login_required
def ultimos_cierres_negocio():
    sucursal_id = current_user.sucursal_id or 1
    empleado_id = current_user.empleado.id if current_user.empleado else None
    is_admin = current_user.rol == 'admin'
    query = Pedido.query.filter_by(sucursal_id=sucursal_id, estado='cerrado')
    if not is_admin and empleado_id:
        query = query.filter_by(empleado_id=empleado_id)
    pedidos = query.order_by(Pedido.fecha.desc()).limit(50).all()
    result = []
    for pedido in pedidos:
        mesa = db.session.get(Mesa, pedido.mesa_id)
        items = PedidoItem.query.filter_by(pedido_id=pedido.id).all()
        empleado_info = None
        if pedido.empleado:
            empleado_info = f"{pedido.empleado.nombre} {pedido.empleado.apellido}"
        result.append({
            'pedido_id': pedido.id,
            'mesa_numero': mesa.numero if mesa else '?',
            'mesa_nombre': mesa.nombre if mesa and mesa.nombre else ('Mesa ' + str(mesa.numero) if mesa else '?'),
            'fecha': pedido.fecha.strftime('%d/%m/%Y %H:%M') if pedido.fecha else '',
            'total': pedido.total or 0,
            'items_count': len(items),
            'empleado': empleado_info,
            'notas': pedido.notas,
            'items': [{
                'producto': i.producto.nombre if i.producto else '',
                'cantidad': i.cantidad,
                'precio_unitario': i.precio_unitario,
                'subtotal': i.subtotal,
                'silla': i.silla,
                'notas': i.notas
            } for i in items]
        })
    return jsonify(result)

def _eventos_del_dia(fecha):
    """Agrupa los eventos de un día por mesa (más reciente primero)."""
    eventos = EventoMesa.query.filter(EventoMesa.fecha == fecha)\
        .order_by(EventoMesa.hora.desc()).all()
    grupos = {}
    orden = []
    for ev in eventos:
        clave = ev.mesa_nombre or 'Mesa'
        if clave not in grupos:
            grupos[clave] = []
            orden.append(clave)
        grupos[clave].append({
            'id': ev.id,
            'hora': ev.hora.strftime('%H:%M') if ev.hora else '',
            'tipo': ev.tipo,
            'silla': ev.silla,
            'texto': ev.detalle,
            'colaborador': ev.colaborador,
        })
    return [{'mesa': m, 'cantidad': len(grupos[m]), 'eventos': grupos[m]} for m in orden], len(eventos)

@app.route('/api/negocio-ahora/eventos')
@login_required
def eventos_mesas_dia():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Acceso no autorizado'}), 403
    hoy = datetime.now().date()
    dia = (request.args.get('dia') or 'hoy').lower()
    fecha = hoy if dia != 'ayer' else hoy - timedelta(days=1)
    mesas, total = _eventos_del_dia(fecha)
    return jsonify({
        'success': True,
        'dia': 'hoy' if dia != 'ayer' else 'ayer',
        'fecha': fecha.strftime('%d/%m/%Y'),
        'total': total,
        'mesas': mesas,
    })

@app.route('/negocio-ahora/eventos/pdf')
@login_required
def eventos_mesas_pdf():
    if current_user.rol != 'admin':
        flash('Acceso no autorizado.', 'danger')
        return redirect(url_for('negocio_ahora'))
    hoy = datetime.now().date()
    dia = (request.args.get('dia') or 'hoy').lower()
    fecha = hoy if dia != 'ayer' else hoy - timedelta(days=1)
    mesas, total = _eventos_del_dia(fecha)
    sucursal = Sucursal.query.first()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm,
                            leftMargin=1.5*cm, rightMargin=1.5*cm)
    styles = getSampleStyleSheet()
    elements = []

    if sucursal and sucursal.logo:
        logo_path = os.path.join(app.config['UPLOAD_FOLDER'], sucursal.logo)
        if os.path.exists(logo_path):
            logo = Image(logo_path, width=4*cm, height=2.5*cm)
            logo.hAlign = 'CENTER'
            elements.append(logo)
            elements.append(Spacer(1, 0.3*cm))
    titulo_dia = 'Hoy' if dia != 'ayer' else 'Ayer'
    elements.append(Paragraph(f'Bitacora de Mesas y Cocina - {titulo_dia} ({fecha.strftime("%d/%m/%Y")})',
                              styles['Heading2']))
    elements.append(Paragraph(f'{total} evento(s) registrado(s)', styles['Normal']))
    elements.append(Spacer(1, 0.5*cm))

    if not mesas:
        elements.append(Paragraph('Sin eventos registrados para este dia.', styles['Normal']))
    else:
        for g in mesas:
            elements.append(Paragraph(f"{g['mesa']} - {g['cantidad']} evento(s)", styles['Heading3']))
            data = [['Hora', 'Detalle', 'Silla', 'Colaborador']]
            for ev in g['eventos'][::-1]:  # orden cronologico dentro de cada mesa
                data.append([
                    ev['hora'],
                    Paragraph(ev['texto'] or '', styles['Normal']),
                    ev['silla'] or '-',
                    ev['colaborador'] or '-',
                ])
            table = Table(data, colWidths=[1.6*cm, 9.4*cm, 1.5*cm, 5*cm], repeatRows=1)
            table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B4513')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 9),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#FFF8DC')]),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ]))
            elements.append(table)
            elements.append(Spacer(1, 0.5*cm))

    # Fondo de la hoja: marrón clarito (se dibuja antes que el contenido).
    def _fondo_pdf(canvas, doc_):
        canvas.saveState()
        canvas.setFillColor(colors.HexColor('#F5E6D3'))
        canvas.rect(0, 0, A4[0], A4[1], stroke=0, fill=1)
        canvas.restoreState()

    doc.build(elements, onFirstPage=_fondo_pdf, onLaterPages=_fondo_pdf)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f'bitacora_mesas_{fecha.strftime("%Y%m%d")}.pdf',
                     mimetype='application/pdf')

@app.route('/api/pedido/item/<int:item_id>/eliminar', methods=['POST'])
@login_required
def eliminar_item_pedido(item_id):
    item = db.session.get(PedidoItem, item_id)
    if item:
        pedido = db.session.get(Pedido, item.pedido_id)
        producto_nombre = item.producto.nombre if item.producto else 'Producto'
        detalle = f"{item.cantidad}x {producto_nombre} — ${item.subtotal:,.0f}".replace(',', '.')
        silla_item = item.silla
        mesa = db.session.get(Mesa, pedido.mesa_id) if pedido else None
        db.session.delete(item)
        if pedido:
            pedido.total = db.session.query(db.func.sum(PedidoItem.subtotal)).filter_by(pedido_id=pedido.id).scalar() or 0
            if pedido.total == 0:
                if mesa:
                    mesa.ocupada = False
                db.session.delete(pedido)
        registrar_evento_mesa(mesa, 'item_eliminado', detalle, silla=silla_item)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/pedido/<int:pedido_id>/cerrar', methods=['POST'])
@login_required
def cerrar_pedido(pedido_id):
    pedido = db.session.get(Pedido, pedido_id)
    if pedido:
        pedido.estado = 'cerrado'
        pedido.cerrado = True
        pedido.total = db.session.query(db.func.sum(PedidoItem.subtotal)).filter_by(pedido_id=pedido.id).scalar() or 0
        mesa = db.session.get(Mesa, pedido.mesa_id)
        if mesa:
            mesa.ocupada = False
        mov = Movimiento(sucursal_id=pedido.sucursal_id, tipo='ingreso', categoria='venta',
                         monto=pedido.total,
                         descripcion=f"Pedido #{pedido.id} - Mesa {mesa.numero if mesa else ''}",
                         medio_pago=(request.json or {}).get('medio_pago', 'efectivo') if request.is_json else 'efectivo',
                         pedido_id=pedido.id,
                         usuario_id=current_user.id)
        db.session.add(mov)
        registrar_evento_mesa(mesa, 'cerrado',
                              f"Pedido cerrado y cobrado — ${pedido.total:,.0f}".replace(',', '.'))
        db.session.commit()
        return jsonify({'success': True, 'total': pedido.total})
    return jsonify({'success': False}), 404

@app.route('/api/pedido/<int:pedido_id>/asignar-mesero', methods=['POST'])
@login_required
def asignar_mesero(pedido_id):
    data = request.json
    empleado_id = data.get('empleado_id')
    pedido = db.session.get(Pedido, pedido_id)
    if pedido:
        pedido.empleado_id = empleado_id
        mesa = db.session.get(Mesa, pedido.mesa_id)
        if empleado_id:
            empl = db.session.get(Empleado, empleado_id)
            detalle = f"Colaborador asignado: {empl.nombre} {empl.apellido}" if empl else 'Colaborador asignado'
        else:
            detalle = 'Colaborador retirado del pedido'
        registrar_evento_mesa(mesa, 'colaborador', detalle)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/pedido/<int:pedido_id>/entregar', methods=['POST'])
@login_required
def entregar_pedido(pedido_id):
    pedido = db.session.get(Pedido, pedido_id)
    if pedido:
        pedido.entregado = True
        pedido.fecha_entrega = datetime.utcnow()
        mesa = db.session.get(Mesa, pedido.mesa_id)
        registrar_evento_mesa(mesa, 'entregado', 'Pedido entregado a la mesa')
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/cocina/pedidos')
@login_required
def cocina_pedidos():
    sucursal_id = current_user.sucursal_id or 1
    pedidos = Pedido.query.filter_by(sucursal_id=sucursal_id, estado='abierto').all()
    result = []
    for pedido in pedidos:
        items = PedidoItem.query.filter_by(pedido_id=pedido.id).all()
        mesa = db.session.get(Mesa, pedido.mesa_id)
        items_data = [{
            'id': i.id, 'producto': i.producto.nombre if i.producto else '',
            'silla': i.silla, 'cantidad': i.cantidad,
            'notas': i.notas, 'cocina_estado': i.cocina_estado
        } for i in items]
        result.append({
            'pedido_id': pedido.id,
            'mesa_id': pedido.mesa_id,
            'mesa_nombre': mesa.nombre if mesa else f'Mesa {mesa.numero}' if mesa else '?',
            'items': items_data,
            'entregado': pedido.entregado
        })
    return jsonify(result)

@app.route('/api/cocina/item/<int:item_id>/listo', methods=['POST'])
@login_required
def cocina_marcar_listo(item_id):
    item = db.session.get(PedidoItem, item_id)
    if item:
        item.cocina_estado = 'listo'
        pedido = db.session.get(Pedido, item.pedido_id)
        mesa = db.session.get(Mesa, pedido.mesa_id) if pedido else None
        nombre = item.producto.nombre if item.producto else 'Producto'
        registrar_evento_mesa(mesa, 'cocina_listo',
                              f"{item.cantidad}x {nombre} listo en cocina", silla=item.silla)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/cocina/item/<int:item_id>/pendiente', methods=['POST'])
@login_required
def cocina_marcar_pendiente(item_id):
    item = db.session.get(PedidoItem, item_id)
    if item:
        item.cocina_estado = 'pendiente'
        pedido = db.session.get(Pedido, item.pedido_id)
        mesa = db.session.get(Mesa, pedido.mesa_id) if pedido else None
        nombre = item.producto.nombre if item.producto else 'Producto'
        registrar_evento_mesa(mesa, 'cocina_pendiente',
                              f"{item.cantidad}x {nombre} volvió a pendiente en cocina", silla=item.silla)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/usuario/<int:usuario_id>/editar', methods=['POST'])
@login_required
def editar_usuario(usuario_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    usuario = db.session.get(Usuario, usuario_id)
    if not usuario:
        return jsonify({'success': False}), 404
    data = request.json
    if 'username' in data:
        username = str(data['username']).strip()
        if not username:
            return jsonify({'success': False, 'error': 'Username requerido'}), 400
        existente = Usuario.query.filter(Usuario.username == username).filter(Usuario.id != usuario.id).first()
        if existente:
            return jsonify({'success': False, 'error': 'El usuario ya existe'}), 400
        usuario.username = username
    if 'rol' in data:
        usuario.rol = data['rol']
    if 'activo' in data:
        usuario.activo = data['activo']
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/usuario/crear', methods=['POST'])
@login_required
def crear_usuario_directo():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    data = request.json
    username = data.get('username', '').strip()
    empleado_id = data.get('empleado_id')
    if not username:
        return jsonify({'success': False, 'error': 'Username requerido'})
    if Usuario.query.filter_by(username=username).first():
        return jsonify({'success': False, 'error': 'El usuario ya existe'})
    usuario = Usuario(username=username, rol='empleado', must_change_password=True,
                      sucursal_id=current_user.sucursal_id or 1)
    usuario.set_password('123456')
    db.session.add(usuario)
    db.session.flush()
    if empleado_id:
        emp = db.session.get(Empleado, empleado_id)
        if emp:
            emp.usuario_id = usuario.id
    db.session.commit()
    return jsonify({'success': True})

# ==================== CARTA EMPLEADO ====================

@app.route('/carta-empleado')
@login_required
def carta_empleado():
    return render_template('carta_empleado.html')


@app.route('/api/carta/pdf')
@login_required
def descargar_carta_pdf():
    sucursal = Sucursal.query.first()
    categorias = CategoriaProducto.query.filter_by(sucursal_id=(sucursal.id if sucursal else 1), activa=True).order_by(CategoriaProducto.orden, CategoriaProducto.nombre).all()

    buffer = io.BytesIO()
    page_bg = colors.HexColor('#E7D8C8')      # fondo claro, cálido y elegante (un solo color)
    ink = colors.HexColor('#3B2418')
    ink_soft = colors.HexColor('#6B4E3D')
    accent = colors.HexColor('#7A4A2E')
    line = colors.HexColor('#BFA792')
    line_soft = colors.HexColor('#D2C2B2')

    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=1.9*cm, bottomMargin=1.8*cm, leftMargin=1.9*cm, rightMargin=1.9*cm)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name='CatName', parent=styles['Heading2'], fontSize=12.5, leading=16, textColor=accent, spaceBefore=0, spaceAfter=0, fontName='Helvetica-Bold', letterSpacing=0.5))
    styles.add(ParagraphStyle(name='ProdName', parent=styles['Normal'], fontSize=10.6, leading=13, textColor=ink, fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='ProdDesc', parent=styles['Normal'], fontSize=8.7, leading=11, textColor=ink_soft, fontName='Helvetica'))
    styles.add(ParagraphStyle(name='ProdPrice', parent=styles['Normal'], fontSize=10.6, leading=13, alignment=2, textColor=ink, fontName='Helvetica-Bold'))
    styles.add(ParagraphStyle(name='CartaEmpty', parent=styles['Normal'], fontSize=10.5, leading=14, alignment=TA_CENTER, textColor=ink_soft, spaceBefore=30, spaceAfter=20))

    elements = []

    # Encabezado: logo protagonista (más ancho, misma altura), sin nombre/texto comercial
    if sucursal and sucursal.logo:
        logo_path = os.path.join(app.config['UPLOAD_FOLDER'], sucursal.logo)
        if os.path.exists(logo_path):
            try:
                logo = Image(logo_path, width=5.38*cm, height=2.8*cm)  # más ancho, misma altura
                logo.hAlign = 'CENTER'
                elements.append(Spacer(1, 0.05*cm))
                elements.append(logo)
                elements.append(Spacer(1, 0.28*cm))
            except Exception:
                pass

    # divisor elegante
    elements.append(Table([['']], colWidths=[doc.width], style=TableStyle([
        ('LINEABOVE', (0,0), (-1,-1), 0.8, line),
        ('LINEBELOW', (0,0), (-1,-1), 0.4, line_soft),
        ('TOPPADDING', (0,0), (-1,-1), 2),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2),
    ])))
    elements.append(Spacer(1, 0.35*cm))

    hay_productos = False
    for cat in categorias:
        productos = Producto.query.filter_by(categoria_id=cat.id, activo=True).order_by(Producto.nombre).all()
        if not productos:
            continue
        hay_productos = True
        cat_name = html_escape(str(cat.nombre or 'Categoría')).upper()

        # encabezado de categoría sobrio
        cat_table = Table([[Paragraph(cat_name, styles['CatName'])]], colWidths=[doc.width])
        cat_table.setStyle(TableStyle([
            ('LEFTPADDING', (0,0), (-1,-1), 0),
            ('RIGHTPADDING', (0,0), (-1,-1), 0),
            ('TOPPADDING', (0,0), (-1,-1), 2),
            ('BOTTOMPADDING', (0,0), (-1,-1), 5),
            ('LINEBELOW', (0,0), (-1,-1), 0.8, line),
        ]))
        elements.append(cat_table)
        elements.append(Spacer(1, 0.10*cm))

        rows = []
        for p in productos:
            nombre = html_escape(str(p.nombre or ''))
            desc = html_escape(str(p.descripcion or '')).strip()
            if desc:
                name_cell = [Paragraph(nombre, styles['ProdName']), Spacer(1, 0.04*cm), Paragraph(desc, styles['ProdDesc'])]
            else:
                name_cell = [Paragraph(nombre, styles['ProdName'])]
            precio_val = float(p.precio or 0)
            precio = f"$ {precio_val:,.0f}".replace(',', '.')
            rows.append([name_cell, Paragraph(precio, styles['ProdPrice'])])

        table = Table(rows, colWidths=[doc.width - 3.2*cm, 3.2*cm])
        ts = [
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('ALIGN', (1,0), (1,-1), 'RIGHT'),
            ('LEFTPADDING', (0,0), (-1,-1), 6),
            ('RIGHTPADDING', (0,0), (-1,-1), 6),
            ('TOPPADDING', (0,0), (-1,-1), 7),
            ('BOTTOMPADDING', (0,0), (-1,-1), 7),
            ('ROWBACKGROUNDS', (0,0), (-1,-1), [colors.HexColor('#DCCEBE'), colors.HexColor('#EDE3D8')]),
        ]
        if len(rows) > 1:
            ts.append(('LINEBELOW', (0,0), (-1,-2), 0.25, line_soft))
        table.setStyle(TableStyle(ts))
        elements.append(table)
        elements.append(Spacer(1, 0.30*cm))

    if not hay_productos:
        elements.append(Paragraph('No hay productos cargados en la carta por el momento.', styles['CartaEmpty']))

    def _decorate(canvas, doc_obj):
        canvas.saveState()
        w, h = A4
        # fondo claro único
        canvas.setFillColor(page_bg)
        canvas.rect(0, 0, w, h, stroke=0, fill=1)
        # marco sutil
        margin = 1.1*cm
        canvas.setStrokeColor(colors.HexColor('#CDBAA8'))
        canvas.setLineWidth(0.6)
        canvas.roundRect(margin, margin, w - 2*margin, h - 2*margin, 8, stroke=1, fill=0)
        # pie de página discreto
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(colors.HexColor('#8A7466'))
        canvas.drawCentredString(w / 2, 0.72*cm, f"Página {doc_obj.page}")
        canvas.restoreState()

    doc.build(elements, onFirstPage=_decorate, onLaterPages=_decorate)
    buffer.seek(0)
    nombre_negocio = (sucursal.nombre if sucursal and sucursal.nombre else 'carta')
    safe_name = (nombre_negocio or 'carta').lower().replace(' ', '_')
    return send_file(buffer, as_attachment=True, download_name=f"carta_{safe_name}.pdf", mimetype='application/pdf')

# ==================== MENÚ / CARTA ====================

@app.route('/api/menu')
@login_required
def get_menu():
    sucursal_id = current_user.sucursal_id or 1
    categorias = CategoriaProducto.query.filter_by(sucursal_id=sucursal_id, activa=True).order_by(CategoriaProducto.orden).all()
    result = []
    for cat in categorias:
        productos = Producto.query.filter_by(categoria_id=cat.id, activo=True).all()
        result.append({
            'id': cat.id, 'nombre': cat.nombre,
            'productos': [{
                'id': p.id, 'nombre': p.nombre, 'descripcion': p.descripcion,
                'precio': p.precio, 'stock': p.stock
            } for p in productos]
        })
    return jsonify(result)

# ==================== CONFIGURACION ====================

@app.route('/reservas')
@login_required
def reservas_admin():
    if current_user.rol != 'admin':
        return redirect(url_for('negocio_ahora'))
    return render_template('reservas.html')

def _reserva_row_to_front(r):
    # r can be a tfe_sheets dict (Spanish headers) or a SQLAlchemy Reserva
    if isinstance(r, dict):
        fecha_raw = str(r.get('Fecha de la reserva', '') or r.get('fecha', '') or '').strip()
        fecha_iso = ''
        fecha_display = fecha_raw
        for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
            try:
                dt = datetime.strptime(fecha_raw, fmt)
                fecha_iso = dt.strftime('%Y-%m-%d')
                fecha_display = dt.strftime('%d/%m/%Y')
                break
            except Exception:
                pass
        hora = str(r.get('Hora de la reserva', '') or r.get('hora', '') or '').strip()
        personas = r.get('Cantidad de personas', r.get('personas', r.get('cantidad_personas', '')))
        try:
            personas = int(personas)
        except Exception:
            personas = str(personas or '').strip()
        tel = str(r.get('WhatsApp', '') or r.get('telefono', '') or '').strip()
        estado = str(r.get('Estado', '') or r.get('estado', '') or 'Pendiente').strip()
        return {
            'id': r.get('_row', r.get('id')),
            'nombre': str(r.get('Nombre', r.get('nombre', '')) or '').strip(),
            'apellido': str(r.get('Apellido', r.get('apellido', '')) or '').strip(),
            'dni': str(r.get('DNI', r.get('dni', '')) or '').strip(),
            'telefono': tel,
            'fecha': fecha_display,
            'fecha_iso': fecha_iso,
            'hora': hora,
            'personas': personas,
            'cantidad_personas': personas,
            'estado': estado,
            'notas': str(r.get('Notas', r.get('notas', '')) or '').strip(),
            'reservado_por': str(r.get('Reservado por', r.get('reservado_por', '')) or '').strip(),
            'leida': bool(r.get('_leida', False)),
        }
    # SQLAlchemy model
    fecha_iso = r.fecha.strftime('%Y-%m-%d') if r.fecha else ''
    fecha_display = r.fecha.strftime('%d/%m/%Y') if r.fecha else ''
    return {
        'id': r.id,
        'nombre': r.nombre or '',
        'apellido': r.apellido or '',
        'dni': r.dni or '',
        'telefono': r.telefono or '',
        'fecha': fecha_display,
        'fecha_iso': fecha_iso,
        'hora': r.hora or '',
        'personas': r.cantidad_personas or 0,
        'cantidad_personas': r.cantidad_personas or 0,
        'estado': r.estado or 'pendiente',
        'notas': r.notas or '',
        'reservado_por': '',
        'leida': True,
    }


@app.route('/api/admin/reservas', methods=['GET'])
@login_required
def api_admin_reservas():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    # Preferir Google Sheets (fuente de verdad segun RESERVAS.md); fallback a SQLite.
    # Por defecto se usa la cache en memoria para que la pagina cargue al instante.
    # Con ?refresh=1 se fuerza una lectura nueva; si Google falla, se usa lo ultimo.
    refresh = str(request.args.get('refresh', '')).lower() in ('1', 'true', 'si', 'sí')
    warning = ''
    try:
        import tfe_sheets
        rows = tfe_sheets.listar_reservas(use_cache=not refresh)
        reservas = [_reserva_row_to_front(r) for r in rows]
        payload = {'success': True, 'reservas': reservas}
        if tfe_sheets.esta_desactualizado(tfe_sheets.TAB_RESERVAS):
            payload['warning'] = (
                'Mostrando los últimos datos guardados: no hay conexión con Google Sheets.'
            )
        return jsonify(payload)
    except Exception as exc:
        warning = str(exc)
    try:
        hoy = date.today()
        reservas = Reserva.query.filter(Reserva.fecha >= hoy - timedelta(days=365)).order_by(Reserva.fecha.desc()).all()
        payload = {'success': True, 'reservas': [_reserva_row_to_front(r) for r in reservas]}
        if warning:
            payload['warning'] = warning
        return jsonify(payload)
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/admin/reservas', methods=['POST'])
@login_required
def api_admin_reservas_crear():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    data = request.get_json(silent=True) or {}
    try:
        import tfe_sheets
        result = tfe_sheets.crear_reserva_admin(data)
        try:
            _mail_reserva_async(result if isinstance(result, dict) else data, origen='Admin')
        except Exception:
            pass
        return jsonify({'success': True, 'reserva': result})
    except Exception:
        try:
            nombre = str(data.get('nombre', '')).strip()
            apellido = str(data.get('apellido', '')).strip()
            dni = str(data.get('dni', '')).strip()
            telefono = str(data.get('telefono', '')).strip()
            fecha_txt = str(data.get('fecha', '')).strip()
            hora = str(data.get('hora', '')).strip()
            personas = int(data.get('personas') or data.get('cantidad_personas') or 1)
            notas = str(data.get('notas', '')).strip()
            estado = str(data.get('estado', 'Pendiente')).strip().lower()
            if not (nombre and apellido and dni and telefono and fecha_txt and hora):
                return jsonify({'success': False, 'error': 'Faltan datos obligatorios'}), 400
            fecha = None
            for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
                try:
                    fecha = datetime.strptime(fecha_txt, fmt).date()
                    break
                except Exception:
                    pass
            if fecha is None:
                return jsonify({'success': False, 'error': 'Fecha invalida'}), 400
            reserva = Reserva(sucursal_id=current_user.sucursal_id or 1, nombre=nombre, apellido=apellido,
                              dni=dni, telefono=telefono, fecha=fecha, hora=hora,
                              cantidad_personas=personas, notas=notas, estado=estado or 'pendiente')
            db.session.add(reserva)
            db.session.commit()
            try:
                _mail_reserva_async({
                    'nombre': nombre, 'apellido': apellido, 'dni': dni, 'telefono': telefono,
                    'fecha': fecha_txt, 'hora': hora, 'personas': personas, 'notas': notas
                }, origen='Admin')
            except Exception:
                pass
            return jsonify({'success': True, 'reserva': _reserva_row_to_front(reserva)})
        except Exception as e2:
            return jsonify({'success': False, 'error': str(e2)}), 500


@app.route('/api/admin/reservas/<int:reserva_id>', methods=['POST'])
@login_required
def api_admin_reservas_actualizar(reserva_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    data = request.get_json(silent=True) or {}
    esperado = data.get('_esperado')
    try:
        import tfe_sheets
        result = tfe_sheets.actualizar_reserva(reserva_id, data, esperado=esperado)
        return jsonify({'success': True, 'reserva': result})
    except Exception:
        reserva = db.session.get(Reserva, reserva_id)
        if not reserva:
            return jsonify({'success': False, 'error': 'Reserva no encontrada'}), 404
        if 'nombre' in data: reserva.nombre = str(data['nombre']).strip()
        if 'apellido' in data: reserva.apellido = str(data['apellido']).strip()
        if 'dni' in data: reserva.dni = str(data['dni']).strip()
        if 'telefono' in data: reserva.telefono = str(data['telefono']).strip()
        if 'hora' in data: reserva.hora = str(data['hora']).strip()
        if 'notas' in data: reserva.notas = str(data['notas']).strip()
        if 'estado' in data: reserva.estado = str(data['estado']).strip().lower()
        if 'personas' in data or 'cantidad_personas' in data:
            try:
                reserva.cantidad_personas = int(data.get('personas') or data.get('cantidad_personas') or reserva.cantidad_personas)
            except Exception:
                pass
        if 'fecha' in data:
            for fmt in ('%Y-%m-%d', '%d/%m/%Y'):
                try:
                    reserva.fecha = datetime.strptime(str(data['fecha']).strip(), fmt).date()
                    break
                except Exception:
                    pass
        db.session.commit()
        return jsonify({'success': True, 'reserva': _reserva_row_to_front(reserva)})


@app.route('/api/admin/reservas/<int:reserva_id>/estado', methods=['POST'])
@login_required
def api_admin_reservas_estado(reserva_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    data = request.get_json(silent=True) or {}
    estado = data.get('estado')
    esperado = data.get('_esperado')
    try:
        import tfe_sheets
        result = tfe_sheets.cambiar_estado_reserva(reserva_id, estado, esperado=esperado)
        return jsonify({'success': True, 'reserva': result})
    except Exception:
        reserva = db.session.get(Reserva, reserva_id)
        if not reserva:
            return jsonify({'success': False, 'error': 'Reserva no encontrada'}), 404
        reserva.estado = str(estado or reserva.estado).strip().lower()
        db.session.commit()
        return jsonify({'success': True, 'reserva': _reserva_row_to_front(reserva)})


@app.route('/api/admin/reservas/<int:reserva_id>', methods=['DELETE'])
@login_required
def api_admin_reservas_eliminar(reserva_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    data = request.get_json(silent=True) or {}
    esperado = data.get('_esperado')
    try:
        import tfe_sheets
        tfe_sheets.eliminar_reserva(reserva_id, esperado=esperado)
        return jsonify({'success': True})
    except Exception:
        reserva = db.session.get(Reserva, reserva_id)
        if not reserva:
            return jsonify({'success': False, 'error': 'Reserva no encontrada'}), 404
        db.session.delete(reserva)
        db.session.commit()
        return jsonify({'success': True})


@app.route('/api/admin/suscriptores', methods=['GET'])
@login_required
def api_admin_suscriptores():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    refresh = str(request.args.get('refresh', '')).lower() in ('1', 'true', 'si', 'sí')
    warning = ''
    suscriptores = []
    reservas = []
    try:
        import tfe_sheets
        suscriptores = tfe_sheets.listar_suscriptores(use_cache=not refresh)
    except Exception as exc:
        # Si Google no responde y todavía no hay cache, la página igual carga.
        warning = 'No se pudieron leer los suscriptores (%s).' % exc
        tfe_sheets = None

    out = []
    for s in suscriptores:
        out.append({
            'nombre': str(s.get('Nombre', '') or '').strip(),
            'apellido': str(s.get('Apellido', '') or '').strip(),
            'dni': str(s.get('DNI', '') or '').strip(),
            'telefono': str(s.get('WhatsApp', '') or '').strip(),
            'horario': str(s.get('_horario', '') or s.get('Horario de trabajo', '') or '').strip(),
            'preferencial': bool(s.get('_preferencial', False)),
            'nacimiento': str(s.get('_nacimiento_txt', '') or s.get('Fecha de nacimiento', '') or '').strip(),
            'registro': str(s.get('Fecha de registro', '') or '').strip(),
        })

    if tfe_sheets is not None:
        try:
            reservas = tfe_sheets.listar_reservas(use_cache=not refresh)
        except Exception:
            reservas = []

    conteo = {}
    for r in reservas:
        estado = str(r.get('Estado', '') or '').strip().lower()
        if estado in ('cancelado', 'cancelada'):
            continue
        dni = str(r.get('DNI', '') or '').strip()
        if not dni:
            continue
        if dni not in conteo:
            conteo[dni] = {'nombre': str(r.get('Nombre','') or '').strip(), 'apellido': str(r.get('Apellido','') or '').strip(),
                           'dni': dni, 'telefono': str(r.get('WhatsApp','') or '').strip(), 'horario': '', 'reservas': 0,
                           'preferencial': False, 'nacimiento': '', 'registro': ''}
        conteo[dni]['reservas'] += 1
    por_dni = {str(s.get('dni','')).strip(): s for s in out}
    for dni, h in conteo.items():
        s = por_dni.get(dni)
        if s:
            h['horario'] = s.get('horario', '')
            h['preferencial'] = bool(s.get('preferencial', False))
            h['nacimiento'] = s.get('nacimiento', '')
            h['registro'] = s.get('registro', '')
            if not h['nombre']:
                h['nombre'] = s.get('nombre','')
                h['apellido'] = s.get('apellido','')
                h['telefono'] = s.get('telefono','')
    habitues = sorted(conteo.values(), key=lambda x: (-x.get('reservas',0), x.get('nombre','')))
    payload = {'success': True, 'suscriptores': out, 'habitues': habitues}
    if warning:
        payload['warning'] = warning
    elif tfe_sheets is not None and (
            tfe_sheets.esta_desactualizado(tfe_sheets.TAB_SUSCRIPTORES) or
            tfe_sheets.esta_desactualizado(tfe_sheets.TAB_RESERVAS)):
        payload['warning'] = (
            'Mostrando los últimos datos guardados: no hay conexión con Google Sheets.'
        )
    return jsonify(payload)


@app.route('/api/admin/suscriptores', methods=['POST'])
@login_required
def api_admin_suscriptor_crear():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Sin permiso'}), 403
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    try:
        import tfe_sheets
        sub = tfe_sheets.registrar_suscriptor(data)
        try:
            _mail_registro_cliente_async(sub, origen='Admin')
        except Exception:
            pass
        return jsonify({'success': True, 'suscriptor': sub})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


@app.route('/api/admin/suscriptores/<dni>', methods=['DELETE'])
@login_required
def api_admin_suscriptor_eliminar(dni):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Sin permiso'}), 403
    try:
        import tfe_sheets
        tfe_sheets.eliminar_suscriptor(dni)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


@app.route('/portal/perfil', methods=['POST'])
def portal_perfil_actualizar():
    sus = _portal_suscriptor()
    if not sus:
        return jsonify({'success': False, 'error': 'Inicia sesion para editar tus datos.'}), 401
    data = _portal_payload()
    try:
        import tfe_sheets
        actualizado = tfe_sheets.actualizar_suscriptor(sus.get('dni'), data)
        session[PORTAL_SESSION_KEY] = actualizado
        return jsonify({'success': True, 'suscriptor': actualizado})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 400


@app.route('/api/admin/suscriptores/<dni>/preferencial', methods=['POST'])
@login_required
def api_admin_suscriptor_preferencial(dni):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403
    data = request.get_json(silent=True) or {}
    preferencial = bool(data.get('preferencial'))
    try:
        import tfe_sheets
        tfe_sheets.marcar_preferencial(dni, preferencial)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/cumpleanos')
@login_required
def api_cumpleanos():
    """Próximos cumpleaños de los suscriptores (bandeja aparte de la campanita)."""
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'No autorizado'}), 403

    dias_txt = str(request.args.get('dias', '45')).strip()
    try:
        dias = max(0, min(366, int(dias_txt)))
    except (TypeError, ValueError):
        dias = 45

    warning = ''
    try:
        import tfe_sheets
        cumpleanos = tfe_sheets.proximos_cumpleanos(dias=dias, use_cache=True)
        if tfe_sheets.esta_desactualizado(tfe_sheets.TAB_SUSCRIPTORES):
            warning = 'Mostrando los últimos datos guardados: no hay conexión con Google Sheets.'
    except Exception:
        return jsonify({
            'success': False,
            'error': 'No pudimos leer los cumpleaños.',
            'cumpleanos': [],
            'hoy': 0,
            'semana': 0,
            'total': 0,
        })

    sucursal = Sucursal.query.first()
    negocio = ((sucursal.nombre if sucursal else '') or 'Time for Events').strip()

    hoy = 0
    semana = 0
    for c in cumpleanos:
        if c.get('es_hoy'):
            hoy += 1
        if c.get('en_semana'):
            semana += 1
        nombre = str(c.get('nombre', '') or '').strip()
        saludo = (
            '¡Feliz cumpleaños, %s! 🎂' % nombre
            if nombre else '¡Feliz cumpleaños! 🎂'
        )
        c['mensaje'] = (
            '%s Que tengas un día hermoso. Te esperamos en %s para celebrar.'
            % (saludo, negocio)
        )

    payload = {
        'success': True,
        'cumpleanos': cumpleanos,
        'hoy': hoy,
        'semana': semana,
        'total': len(cumpleanos),
        'dias': dias,
    }
    if warning:
        payload['warning'] = warning
    return jsonify(payload)


@app.route('/agenda')
@login_required
def agenda():
    if current_user.rol != 'admin':
        flash('Acceso no autorizado.', 'danger')
        return redirect(url_for('negocio_ahora'))
    return render_template('agenda.html')


@app.route('/configuracion')
@login_required
def configuracion():
    if current_user.rol != 'admin':
        flash('Acceso no autorizado.', 'danger')
        return redirect(url_for('negocio_ahora'))

    sucursal = Sucursal.query.first()
    if not sucursal:
        sucursal = Sucursal(nombre='Time for Events')
        db.session.add(sucursal)
        db.session.commit()

    empleados = Empleado.query.filter_by(activo=True).all()
    usuarios = Usuario.query.all()
    categorias = CategoriaProducto.query.filter_by(sucursal_id=sucursal.id).order_by(CategoriaProducto.orden).all()
    productos = Producto.query.filter_by(sucursal_id=sucursal.id).all()
    mesas = Mesa.query.filter_by(sucursal_id=sucursal.id).all()
    proveedores = Proveedor.query.filter_by(sucursal_id=sucursal.id, activo=True).all()
    contactos = ContactoAgenda.query.filter_by(sucursal_id=sucursal.id).all()

    return render_template('configuracion.html', sucursal=sucursal, empleados=empleados,
                           usuarios=usuarios, categorias=categorias, productos=productos,
                           mesas=mesas, proveedores=proveedores, contactos=contactos)

@app.route('/configuracion/sucursal', methods=['POST'])
@login_required
def guardar_sucursal():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    sucursal = Sucursal.query.first()
    if not sucursal:
        sucursal = Sucursal(nombre='Time for Events')
        db.session.add(sucursal)

    sucursal.nombre = request.form.get('nombre', sucursal.nombre)
    sucursal.direccion = request.form.get('direccion', '')
    sucursal.telefono = request.form.get('telefono', '')
    sucursal.email = request.form.get('email', '')
    sucursal.resena = request.form.get('resena', '')
    sucursal.mostrar_email = request.form.get('mostrar_email') == 'on'
    sucursal.mostrar_facebook = request.form.get('mostrar_facebook') == 'on'
    sucursal.mostrar_instagram = request.form.get('mostrar_instagram') == 'on'
    sucursal.mostrar_twitter = request.form.get('mostrar_twitter') == 'on'

    dias = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo']
    horarios = {}
    for d in dias:
        horarios[d] = {
            'abierto': request.form.get('horario_' + d + '_abierto') == 'on',
            'apertura': request.form.get('horario_' + d + '_apertura', '08:00'),
            'cierre': request.form.get('horario_' + d + '_cierre', '22:00')
        }
    sucursal.horarios = json.dumps(horarios)

    if 'logo' in request.files:
        file = request.files['logo']
        if file.filename:
            filename = save_upload(file)
            if filename:
                sucursal.logo = filename

    redes = {}
    redes['facebook'] = request.form.get('facebook', '')
    redes['instagram'] = request.form.get('instagram', '')
    if redes['facebook'] and not redes['facebook'].startswith('http'):
        redes['facebook'] = 'https://' + redes['facebook']
    if redes['instagram'] and not redes['instagram'].startswith('http'):
        redes['instagram'] = 'https://' + redes['instagram']
    redes['twitter'] = request.form.get('twitter', '')
    sucursal.redes_sociales = json.dumps(redes)

    db.session.commit()
    _portal_sync_safe('sucursal_actualizada')
    flash('Datos del negocio actualizados.', 'success')
    return jsonify({'success': True})

# ==================== GESTION MESAS (CONFIG) ====================

@app.route('/api/mesas/guardar-layout', methods=['POST'])
@login_required
def guardar_layout_mesas():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.json
    sucursal_id = Sucursal.query.first().id

    for m_data in data.get('mesas', []):
        mesa_id = m_data.get('id')
        if mesa_id and mesa_id > 0:
            mesa = db.session.get(Mesa, mesa_id)
            if mesa:
                mesa.numero = m_data.get('numero', mesa.numero)
                mesa.nombre = m_data.get('nombre', mesa.nombre)
                mesa.capacidad = m_data.get('capacidad', mesa.capacidad)
                mesa.sillas = json.dumps(m_data.get('sillas', []))
                mesa.pos_x = m_data.get('pos_x', 0)
                mesa.pos_y = m_data.get('pos_y', 0)
                mesa.ancho = m_data.get('ancho', 100)
                mesa.alto = m_data.get('alto', 100)
                mesa.forma = m_data.get('forma', 'rectangular')
                mesa.forma_data = m_data.get('forma_data', '') or ''
                mesa.rotacion = float(m_data.get('rotacion', 0) or 0)
                mesa.activa = m_data.get('activa', True)
                mesa.mesas_unidas = json.dumps(m_data.get('mesas_unidas', []))
        else:
            nueva = Mesa(
                sucursal_id=sucursal_id, numero=m_data.get('numero', 0),
                nombre=m_data.get('nombre', ''), capacidad=m_data.get('capacidad', 4),
                sillas=json.dumps(m_data.get('sillas', [])),
                pos_x=m_data.get('pos_x', 0), pos_y=m_data.get('pos_y', 0),
                ancho=m_data.get('ancho', 100), alto=m_data.get('alto', 100),
                forma=m_data.get('forma', 'rectangular'), forma_data=m_data.get('forma_data', '') or '',
                rotacion=float(m_data.get('rotacion', 0) or 0), activa=True,
                mesas_unidas=json.dumps(m_data.get('mesas_unidas', []))
            )
            db.session.add(nueva)

    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/mesa/<int:mesa_id>', methods=['DELETE'])
@login_required
def eliminar_mesa(mesa_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    mesa = db.session.get(Mesa, mesa_id)
    if mesa:
        db.session.delete(mesa)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/mesas/unir', methods=['POST'])
@login_required
def unir_mesas():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.json
    mesa_ids = data.get('mesas', [])
    if len(mesa_ids) < 2:
        return jsonify({'success': False, 'error': 'Seleccione al menos 2 mesas'})

    mesas = [db.session.get(Mesa, mid) for mid in mesa_ids]
    mesas = [m for m in mesas if m]

    numeros = sorted([m.numero for m in mesas])
    nuevo_nombre = ''.join(str(n) for n in numeros)
    nueva_capacidad = sum(m.capacidad for m in mesas)
    todas_sillas = []
    for m in mesas:
        sillas = json.loads(m.sillas) if m.sillas else []
        todas_sillas.extend(sillas)

    for m in mesas:
        m.mesas_unidas = json.dumps(mesa_ids)
        m.nombre = nuevo_nombre
        m.capacidad = nueva_capacidad
        m.sillas = json.dumps(todas_sillas)

    db.session.commit()
    return jsonify({'success': True, 'nombre': nuevo_nombre})

# ==================== EMPLEADOS ====================

@app.route('/api/empleado', methods=['POST'])
@login_required
def crear_empleado():
    nombre = request.form.get('nombre', '').strip().upper()
    apellido = request.form.get('apellido', '').strip().upper()
    dni = request.form.get('dni', '').strip()

    if not nombre or not apellido or not dni:
        return jsonify({'success': False, 'error': 'Nombre, apellido y DNI son obligatorios'})

    legajo = request.form.get('legajo')
    if legajo is not None:
        legajo = legajo.strip() or None
    if not legajo:
        legajo = generar_legajo_empleado()
    cargo = request.form.get('cargo')
    telefono = request.form.get('telefono')
    tel_emergencia = request.form.get('telefono_emergencia')

    foto = None
    if 'foto' in request.files:
        file = request.files['foto']
        if file and allowed_file(file.filename):
            filename = f"emp_{secure_filename(file.filename)}"
            file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
            foto = filename

    empleado = Empleado(
        sucursal_id=1, nombre=nombre, apellido=apellido, dni=dni,
        legajo=legajo, cargo=cargo, telefono=telefono,
        telefono_emergencia=tel_emergencia, foto=foto
    )
    db.session.add(empleado)
    db.session.commit()

    # Crear usuario automático para el colaborador (ej: Pepito.yerro)
    nombre_part = (nombre.split()[0] if nombre.split() else nombre).lower()
    apellido_part = (apellido.split()[0] if apellido.split() else apellido).lower()
    base_username = f"{nombre_part.capitalize()}.{apellido_part}" if nombre_part else apellido_part
    username = base_username
    counter = 1
    while Usuario.query.filter_by(username=username).first():
        username = f"{base_username}{counter}"
        counter += 1

    usuario = Usuario(username=username, rol='empleado', must_change_password=True,
                      empleado=empleado, sucursal_id=1)
    usuario.set_password('123456')
    db.session.add(usuario)
    db.session.commit()

    empleado.usuario_id = usuario.id
    db.session.commit()

    return jsonify({'success': True, 'username': username})


@app.route('/api/empleado/<int:empleado_id>', methods=['DELETE'])
@login_required
def eliminar_empleado(empleado_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    empleado = db.session.get(Empleado, empleado_id)
    if empleado:
        # Dar de baja: desactivar empleado y eliminar su usuario de acceso
        if empleado.usuario:
            usuario = empleado.usuario
            empleado.usuario_id = None
            db.session.delete(usuario)
        empleado.activo = False
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/empleado/<int:empleado_id>', methods=['PUT'])
@login_required
def actualizar_empleado(empleado_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    empleado = db.session.get(Empleado, empleado_id)
    if empleado is None:
        return jsonify({'success': False}), 404
    data = request.json
    nombre = str(data.get('nombre') or '').strip().upper()
    apellido = str(data.get('apellido') or '').strip().upper()
    dni = str(data.get('dni') or '').strip()
    if not nombre or not apellido or not dni:
        return jsonify({'success': False, 'error': 'Nombre, apellido y DNI son requeridos'}), 400
    if Empleado.query.filter_by(dni=dni).filter(Empleado.id != empleado.id).first():
        return jsonify({'success': False, 'error': 'Ya existe un colaborador con ese DNI'}), 400
    empleado.nombre = nombre
    empleado.apellido = apellido
    empleado.dni = dni
    if 'legajo' in data:
        empleado.legajo = data['legajo'] or ''
    if 'cargo' in data:
        empleado.cargo = data['cargo'] or ''
    if 'telefono' in data:
        empleado.telefono = data['telefono'] or ''
    if 'telefono_emergencia' in data:
        empleado.telefono_emergencia = data['telefono_emergencia'] or ''
    if 'activo' in data:
        empleado.activo = bool(data['activo'])
    db.session.commit()
    return jsonify({'success': True})

# ==================== USUARIOS ====================

@app.route('/api/usuario', methods=['POST'])
@login_required
def crear_usuario():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.json
    username = data.get('username', '').strip()
    empleado_id = data.get('empleado_id')

    if not username:
        return jsonify({'success': False, 'error': 'Username requerido'})

    if Usuario.query.filter_by(username=username).first():
        return jsonify({'success': False, 'error': 'El usuario ya existe'})

    usuario = Usuario(username=username, rol='empleado', must_change_password=True,
                      sucursal_id=current_user.sucursal_id or 1)
    usuario.set_password('123456')
    db.session.add(usuario)
    db.session.flush()

    if empleado_id:
        emp = db.session.get(Empleado, empleado_id)
        if emp:
            emp.usuario_id = usuario.id

    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/usuario/<int:usuario_id>/blanquear', methods=['POST'])
@login_required
def blanquear_password(usuario_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    usuario = db.session.get(Usuario, usuario_id)
    if usuario:
        usuario.set_password('123456')
        usuario.must_change_password = True
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/usuario/<int:usuario_id>', methods=['DELETE'])
@login_required
def eliminar_usuario(usuario_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    usuario = db.session.get(Usuario, usuario_id)
    if not usuario or usuario.rol == 'admin':
        return jsonify({'success': False, 'error': 'No se puede eliminar este usuario'}), 404
    # si estaba asociado a un empleado, desvincular y dar de baja al empleado
    emp = Empleado.query.filter_by(usuario_id=usuario.id).first()
    if emp:
        emp.usuario_id = None
        emp.activo = False
    db.session.delete(usuario)
    db.session.commit()
    return jsonify({'success': True})

# ==================== CATEGORIAS Y PRODUCTOS ====================

@app.route('/api/categoria')
@login_required
def get_categorias():
    sucursal_id = current_user.sucursal_id or 1
    cats = CategoriaProducto.query.filter_by(sucursal_id=sucursal_id, activa=True).order_by(CategoriaProducto.orden).all()
    result = []
    for cat in cats:
        result.append({
            'id': cat.id,
            'nombre': cat.nombre,
            'orden': cat.orden,
            'productos': [{
                'id': p.id,
                'nombre': p.nombre,
                'precio': p.precio,
                'stock': p.stock,
                'descripcion': p.descripcion,
                'activo': p.activo
            } for p in cat.productos if p.activo]
        })
    return jsonify({'categorias': result})

@app.route('/api/categoria', methods=['POST'])
@login_required
def crear_categoria():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.json
    sucursal_id = Sucursal.query.first().id
    cat = CategoriaProducto(sucursal_id=sucursal_id, nombre=data.get('nombre', ''),
                            orden=data.get('orden', 0))
    db.session.add(cat)
    db.session.commit()
    _portal_sync_safe('categoria_creada')
    return jsonify({'success': True, 'id': cat.id})

@app.route('/api/categoria/<int:cat_id>', methods=['DELETE'])
@login_required
def eliminar_categoria(cat_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    cat = db.session.get(CategoriaProducto, cat_id)
    if cat:
        cat.activa = False
        db.session.commit()
        _portal_sync_safe('categoria_eliminada')
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/producto', methods=['POST'])
@login_required
def crear_producto():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.form
    sucursal_id = Sucursal.query.first().id
    prod = Producto(
        sucursal_id=sucursal_id,
        categoria_id=int(data.get('categoria_id', 0)),
        nombre=data.get('nombre', ''),
        descripcion=data.get('descripcion', ''),
        precio=float(data.get('precio', 0)),
        stock=float(data.get('stock', 0)),
        unidad_medida=data.get('unidad_medida', 'unidad')
    )

    if 'imagen' in request.files:
        file = request.files['imagen']
        if file.filename:
            filename = save_upload(file)
            if filename:
                prod.imagen = filename

    db.session.add(prod)
    db.session.commit()
    _portal_sync_safe('producto_creado')
    return jsonify({'success': True, 'id': prod.id})


@app.route('/api/producto/<int:prod_id>', methods=['POST'])
@login_required
def actualizar_producto(prod_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    prod = db.session.get(Producto, prod_id)
    if not prod:
        return jsonify({'success': False, 'error': 'Producto no encontrado'}), 404

    data = request.form
    prod.nombre = data.get('nombre', prod.nombre)
    prod.descripcion = data.get('descripcion', '')
    prod.categoria_id = int(data.get('categoria_id', prod.categoria_id or 0))
    prod.precio = float(data.get('precio', prod.precio or 0))
    prod.stock = float(data.get('stock', prod.stock or 0))
    prod.unidad_medida = data.get('unidad_medida', prod.unidad_medida or 'unidad')
    prod.activo = data.get('activo', '1') == '1'

    if data.get('eliminar_imagen') == '1':
        prod.imagen = None
    if 'imagen' in request.files:
        file = request.files['imagen']
        if file.filename:
            filename = save_upload(file)
            if filename:
                prod.imagen = filename

    db.session.commit()
    _portal_sync_safe('producto_actualizado')
    return jsonify({'success': True, 'id': prod.id})

@app.route('/api/producto/<int:prod_id>', methods=['DELETE'])
@login_required
def eliminar_producto(prod_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    prod = db.session.get(Producto, prod_id)
    if prod:
        prod.activo = False
        db.session.commit()
        _portal_sync_safe('producto_eliminado')
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

# ==================== PROVEEDORES ====================

@app.route('/api/proveedor', methods=['POST'])
@login_required
def crear_proveedor():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403

    data = request.json
    sucursal_id = Sucursal.query.first().id
    prov = Proveedor(
        sucursal_id=sucursal_id, nombre=data.get('nombre', ''),
        razon_social=data.get('razon_social', ''), cuit=data.get('cuit', ''),
        email=data.get('email', ''), telefono=data.get('telefono', ''),
        direccion=data.get('direccion', ''), contacto=data.get('contacto', ''),
        notas=data.get('notas', '')
    )
    db.session.add(prov)
    db.session.commit()
    return jsonify({'success': True, 'id': prov.id})

@app.route('/api/proveedor/<int:prov_id>', methods=['DELETE'])
@login_required
def eliminar_proveedor(prov_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    prov = db.session.get(Proveedor, prov_id)
    if prov:
        prov.activo = False
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

# ==================== AGENDA ====================

def _grupo_de_data(data, sucursal_id):
    """Devuelve el Grupo referenciado por 'grupo_id' o por el texto 'grupo'.
    Si el texto no existe todavia, lo crea."""
    grupo_id = data.get('grupo_id')
    if grupo_id not in (None, ''):
        try:
            grupo = db.session.get(Grupo, int(grupo_id))
        except (TypeError, ValueError):
            grupo = None
        if grupo is None or grupo.sucursal_id != sucursal_id:
            raise ValueError('Grupo invílido')
        return grupo
    nombre = str(data.get('grupo') or '').strip()
    if not nombre:
        return None
    grupo = Grupo.query.filter_by(nombre=nombre).first()
    if grupo is None:
        grupo = Grupo(sucursal_id=sucursal_id, nombre=nombre)
        db.session.add(grupo)
        db.session.flush()
    return grupo

@app.route('/api/contacto', methods=['POST'])
@login_required
def crear_contacto():
    sucursal_id = current_user.sucursal_id or 1
    data = request.json
    try:
        grupo = _grupo_de_data(data, sucursal_id)
    except ValueError:
        return jsonify({'success': False, 'error': 'Grupo invílido'}), 400
    contacto = ContactoAgenda(
        sucursal_id=sucursal_id, nombre=data.get('nombre', ''),
        telefono=data.get('telefono', ''), email=data.get('email', ''),
        grupo_id=grupo.id if grupo else None, notas=data.get('notas', '')
    )
    db.session.add(contacto)
    db.session.commit()
    return jsonify({'success': True, 'id': contacto.id})

@app.route('/api/contacto/<int:contacto_id>', methods=['DELETE'])
@login_required
def eliminar_contacto(contacto_id):
    contacto = db.session.get(ContactoAgenda, contacto_id)
    if contacto:
        db.session.delete(contacto)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/contactos')
@login_required
def get_contactos():
    sucursal_id = current_user.sucursal_id or 1
    contactos = ContactoAgenda.query.filter_by(sucursal_id=sucursal_id).all()
    q = request.args.get('q', '').strip()
    grupo_f = request.args.get('grupo', '').strip()
    sin_grupo = request.args.get('sin_grupo', '') in ('1', 'true', 'si', 'sí')
    resultado = []
    for c in contactos:
        if q:
            texto = ' '.join([c.nombre or '', c.telefono or '',
                              c.email or '', (c.notas or ''),
                              (c.grupo.nombre if c.grupo else '')])
            if q.lower() not in texto.lower():
                continue
        if sin_grupo:
            if c.grupo_id is not None:
                continue
        elif grupo_f:
            g = None
            if grupo_f.isdigit():
                g = db.session.get(Grupo, int(grupo_f))
            else:
                g = Grupo.query.filter_by(nombre=grupo_f).first()
            if g is None or c.grupo_id != g.id:
                continue
        resultado.append({
            'id': c.id, 'nombre': c.nombre, 'telefono': c.telefono,
            'email': c.email, 'grupo': (c.grupo.nombre if c.grupo else ''),
            'grupo_id': c.grupo_id, 'notas': c.notas
        })
    return jsonify(resultado)

# ==================== ASISTENCIA ====================

@app.route('/api/contacto/<int:contacto_id>', methods=['PUT'])
@login_required
def actualizar_contacto(contacto_id):
    contacto = db.session.get(ContactoAgenda, contacto_id)
    if contacto is None:
        return jsonify({'success': False}), 404
    data = request.json
    nombre = str(data.get('nombre') or '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre requerido'}), 400
    try:
        grupo = _grupo_de_data(data, contacto.sucursal_id or (current_user.sucursal_id or 1))
    except ValueError:
        return jsonify({'success': False, 'error': 'Grupo invílido'}), 400
    contacto.nombre = nombre
    if 'telefono' in data:
        contacto.telefono = data['telefono'] or ''
    if 'email' in data:
        contacto.email = data['email'] or ''
    if 'notas' in data:
        contacto.notas = data['notas'] or ''
    if 'grupo' in data or 'grupo_id' in data:
        contacto.grupo_id = grupo.id if grupo else None
    db.session.commit()
    return jsonify({'success': True, 'id': contacto.id})

# ==================== GRUPOS DE CONTACTOS ====================

@app.route('/api/empleado/<int:empleado_id>')
@login_required
def get_empleado(empleado_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    empleado = db.session.get(Empleado, empleado_id)
    if empleado is None:
        return jsonify({'success': False}), 404
    return jsonify({
        'id': empleado.id, 'nombre': empleado.nombre, 'apellido': empleado.apellido,
        'dni': empleado.dni, 'legajo': empleado.legajo, 'cargo': empleado.cargo,
        'telefono': empleado.telefono, 'telefono_emergencia': empleado.telefono_emergencia,
        'activo': bool(empleado.activo)
    })

@app.route('/api/contacto/<int:contacto_id>')
@login_required
def get_contacto(contacto_id):
    contacto = db.session.get(ContactoAgenda, contacto_id)
    if contacto is None:
        return jsonify({'success': False}), 404
    return jsonify({
        'id': contacto.id, 'nombre': contacto.nombre, 'telefono': contacto.telefono,
        'email': contacto.email, 'grupo': (contacto.grupo.nombre if contacto.grupo else ''),
        'grupo_id': contacto.grupo_id,
        'notas': contacto.notas
    })

@app.route('/api/usuario/<int:usuario_id>')
@login_required
def get_usuario(usuario_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    usuario = db.session.get(Usuario, usuario_id)
    if usuario is None:
        return jsonify({'success': False}), 404
    return jsonify({
        'id': usuario.id, 'username': usuario.username,
        'rol': usuario.rol, 'activo': bool(usuario.activo)
    })

@app.route('/api/grupos')
@login_required
def get_grupos():
    sucursal_id = current_user.sucursal_id or 1
    grupos = Grupo.query.filter_by(sucursal_id=sucursal_id).order_by(Grupo.nombre).all()
    conteos = dict(
        db.session.query(ContactoAgenda.grupo_id, db.func.count(ContactoAgenda.id))
        .filter(ContactoAgenda.sucursal_id == sucursal_id)
        .group_by(ContactoAgenda.grupo_id).all()
    )
    resultado = [
        {'id': g.id, 'nombre': g.nombre, 'total': conteos.get(g.id, 0)}
        for g in grupos
    ]
    sin_grupo = conteos.get(None, 0)
    if sin_grupo:
        resultado.append({
            'id': 0, 'nombre': 'Sin grupo', 'total': sin_grupo, 'sin_grupo': True
        })
    return jsonify(resultado)

@app.route('/api/grupo', methods=['POST'])
@login_required
def crear_grupo():
    data = request.json
    nombre = str(data.get('nombre') or '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre del grupo requerido'}), 400
    if Grupo.query.filter_by(nombre=nombre).first():
        return jsonify({'success': False, 'error': 'El grupo ya existe'}), 400
    grupo = Grupo(sucursal_id=current_user.sucursal_id or 1, nombre=nombre)
    db.session.add(grupo)
    db.session.commit()
    return jsonify({'success': True, 'id': grupo.id})

@app.route('/api/grupo/<int:grupo_id>', methods=['PUT'])
@login_required
def editar_grupo(grupo_id):
    grupo = db.session.get(Grupo, grupo_id)
    if grupo is None:
        return jsonify({'success': False}), 404
    data = request.json
    nombre = str(data.get('nombre') or '').strip()
    if not nombre:
        return jsonify({'success': False, 'error': 'Nombre requerido'}), 400
    if Grupo.query.filter(Grupo.nombre == nombre, Grupo.id != grupo.id).first():
        return jsonify({'success': False, 'error': 'Ya existe un grupo con ese nombre'}), 400
    grupo.nombre = nombre
    db.session.commit()
    return jsonify({'success': True})

@app.route('/api/grupo/<int:grupo_id>', methods=['DELETE'])
@login_required
def eliminar_grupo(grupo_id):
    grupo = db.session.get(Grupo, grupo_id)
    if grupo is None:
        return jsonify({'success': False}), 404
    db.session.execute(
        text('UPDATE contacto_agenda SET grupo_id = NULL WHERE grupo_id = :gid'),
        {'gid': grupo_id}
    )
    db.session.delete(grupo)
    db.session.commit()
    return jsonify({'success': True})

# ==================== ASISTENCIA =================

@app.route('/asistencia')
@login_required
def asistencia():
    if current_user.rol != 'admin':
        return redirect(url_for('negocio_ahora'))

    hoy = date.today()
    mes_actual = request.args.get('mes', hoy.month, type=int)
    anio_actual = request.args.get('anio', hoy.year, type=int)

    empleados = Empleado.query.filter_by(activo=True).all()
    asistencias = {}
    for emp in empleados:
        asistencias_list = Asistencia.query.filter(
            Asistencia.empleado_id == emp.id,
            db.extract('month', Asistencia.fecha) == mes_actual,
            db.extract('year', Asistencia.fecha) == anio_actual
        ).all()
        asistencias[emp.id] = [{'fecha': a.fecha.strftime('%Y-%m-%d'), 'hora_entrada': a.hora_entrada, 'hora_salida': a.hora_salida, 'estado': a.estado} for a in asistencias_list]

    return render_template('asistencia.html', empleados=empleados, asistencias=asistencias,
                           mes_actual=mes_actual, anio_actual=anio_actual, hoy=hoy)

@app.route('/api/asistencia/entrada', methods=['POST'])
@login_required
def registrar_entrada():
    data = request.json or {}
    dni = (data.get('dni') or '').strip()
    empleado = Empleado.query.filter_by(dni=dni, activo=True).first()
    if not empleado:
        return jsonify({'success': False, 'error': 'Empleado no encontrado'})

    hoy = date.today()
    abierta = Asistencia.query.filter_by(empleado_id=empleado.id, fecha=hoy, hora_salida=None).filter(Asistencia.hora_entrada.isnot(None)).first()
    if abierta:
        return jsonify({'success': False, 'error': 'Ya tenés una entrada abierta. Marcá la salida antes de volver a entrar.'})

    asistencia = Asistencia(empleado_id=empleado.id, fecha=hoy, hora_entrada=datetime.now(), estado='presente')
    db.session.add(asistencia)
    db.session.commit()

    act = ActividadEmpleado(empleado_id=empleado.id, accion="Registro entrada")
    db.session.add(act)
    db.session.commit()

    return jsonify({'success': True, 'empleado': f"{empleado.nombre} {empleado.apellido}",
                    'hora': datetime.now().strftime('%H:%M:%S')})


@app.route('/api/asistencia/salida', methods=['POST'])
@login_required
def registrar_salida():
    data = request.json or {}
    dni = (data.get('dni') or '').strip()
    empleado = Empleado.query.filter_by(dni=dni, activo=True).first()
    if not empleado:
        return jsonify({'success': False, 'error': 'Empleado no encontrado'})

    hoy = date.today()
    # cerrar el intervalo abierto (entrada sin salida) del día; si hay varios, el más reciente
    asistencia = Asistencia.query.filter_by(empleado_id=empleado.id, fecha=hoy, hora_salida=None).filter(Asistencia.hora_entrada.isnot(None)).order_by(Asistencia.hora_entrada.desc()).first()
    if not asistencia:
        return jsonify({'success': False, 'error': 'No tenés una entrada abierta hoy. Marcá la entrada primero.'})

    asistencia.hora_salida = datetime.now()
    asistencia.estado = 'completo'
    db.session.commit()

    act = ActividadEmpleado(empleado_id=empleado.id, accion="Registro salida")
    db.session.add(act)
    db.session.commit()

    return jsonify({'success': True, 'empleado': f"{empleado.nombre} {empleado.apellido}",
                    'hora': datetime.now().strftime('%H:%M:%S')})


@app.route('/api/asistencia/estado')
@login_required
def get_estado_asistencia():
    if not current_user.empleado:
        return jsonify({'trabajando': False, 'empleado': None})
    hoy = date.today()
    # intervalo abierto = trabajando
    abierta = Asistencia.query.filter_by(empleado_id=current_user.empleado.id, fecha=hoy, hora_salida=None).filter(Asistencia.hora_entrada.isnot(None)).order_by(Asistencia.hora_entrada.desc()).first()
    ultima = Asistencia.query.filter_by(empleado_id=current_user.empleado.id, fecha=hoy).order_by(Asistencia.id.desc()).first()
    trabajando = abierta is not None
    hora_entrada = abierta.hora_entrada.strftime('%H:%M') if abierta and abierta.hora_entrada else (ultima.hora_entrada.strftime('%H:%M') if ultima and ultima.hora_entrada else None)
    hora_salida = None if trabajando else (ultima.hora_salida.strftime('%H:%M') if ultima and ultima.hora_salida else None)
    return jsonify({
        'trabajando': trabajando,
        'empleado_id': current_user.empleado.id,
        'nombre': f"{current_user.empleado.nombre} {current_user.empleado.apellido}",
        'dni': current_user.empleado.dni,
        'hora_entrada': hora_entrada,
        'hora_salida': hora_salida
    })


@app.route('/api/asistencia/empleados-activos')
@login_required
def get_empleados_activos():
    hoy = date.today()
    asistencias = Asistencia.query.filter(
        Asistencia.fecha == hoy,
        Asistencia.hora_entrada.isnot(None),
        Asistencia.hora_salida.is_(None)
    ).all()
    empleado_ids = [a.empleado_id for a in asistencias]
    empleados = Empleado.query.filter(Empleado.id.in_(empleado_ids), Empleado.activo == True).all()
    return jsonify({
        'empleados': [{
            'id': e.id,
            'nombre': e.nombre,
            'apellido': e.apellido,
            'dni': e.dni,
            'cargo': e.cargo
        } for e in empleados]
    })

@app.route('/api/asistencia/empleado/<int:empleado_id>')
@login_required
def get_asistencia_empleado(empleado_id):
    desde = request.args.get('desde')
    hasta = request.args.get('hasta')
    fecha = request.args.get('fecha')

    query = Asistencia.query.filter_by(empleado_id=empleado_id)
    if fecha:
        query = query.filter(Asistencia.fecha == fecha)
    if desde:
        query = query.filter(Asistencia.fecha >= desde)
    if hasta:
        query = query.filter(Asistencia.fecha <= hasta)
    asistencias = query.order_by(Asistencia.fecha.desc(), Asistencia.hora_entrada.desc()).all()

    result = []
    for a in asistencias:
        horas = None
        if a.hora_entrada and a.hora_salida:
            horas = round((a.hora_salida - a.hora_entrada).total_seconds() / 3600, 2)
        result.append({
            'id': a.id, 'fecha': a.fecha.strftime('%d/%m/%Y'),
            'entrada': a.hora_entrada.strftime('%H:%M') if a.hora_entrada else '-',
            'salida': a.hora_salida.strftime('%H:%M') if a.hora_salida else '-',
            'horas': horas,
            'estado': a.estado
        })
    return jsonify(result)


@app.route('/api/mi-asistencia')
@login_required
def get_mi_asistencia():
    if not current_user.empleado:
        return jsonify([])
    desde = request.args.get('desde')
    hasta = request.args.get('hasta')
    query = Asistencia.query.filter_by(empleado_id=current_user.empleado.id)
    if desde:
        query = query.filter(Asistencia.fecha >= desde)
    if hasta:
        query = query.filter(Asistencia.fecha <= hasta)
    asistencias = query.order_by(Asistencia.fecha.desc(), Asistencia.hora_entrada.desc()).all()
    total_horas = 0
    items = []
    for a in asistencias:
        horas = None
        if a.hora_entrada and a.hora_salida:
            h = (a.hora_salida - a.hora_entrada).total_seconds() / 3600
            total_horas += h
            horas = round(h, 2)
        items.append({
            'id': a.id, 'fecha': a.fecha.strftime('%d/%m/%Y'),
            'entrada': a.hora_entrada.strftime('%H:%M') if a.hora_entrada else '-',
            'salida': a.hora_salida.strftime('%H:%M') if a.hora_salida else '-',
            'horas': horas,
            'estado': a.estado
        })
    return jsonify({
        'asistencias': items,
        'total_horas': round(total_horas, 1)
    })


@app.route('/api/mi-asistencia/pdf')
@login_required
def descargar_mi_asistencia_pdf():
    if not current_user.empleado:
        abort(404)
    empleado = current_user.empleado
    desde = request.args.get('desde')
    hasta = request.args.get('hasta')
    query = Asistencia.query.filter_by(empleado_id=empleado.id)
    if desde:
        query = query.filter(Asistencia.fecha >= desde)
    if hasta:
        query = query.filter(Asistencia.fecha <= hasta)
    asistencias = query.order_by(Asistencia.fecha).all()
    sucursal = Sucursal.query.first()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm, leftMargin=2*cm, rightMargin=2*cm)
    styles = getSampleStyleSheet()
    elements = []
    if sucursal and sucursal.logo:
        logo_path = os.path.join(app.config['UPLOAD_FOLDER'], sucursal.logo)
        if os.path.exists(logo_path):
            img = Image(logo_path, width=3*cm, height=3*cm)
            elements.append(img)
    title_style = ParagraphStyle('Title2', parent=styles['Title'], fontSize=16, alignment=TA_CENTER)
    elements.append(Paragraph(sucursal.nombre if sucursal else 'Time for Events', title_style))
    elements.append(Spacer(1, 0.5*cm))
    elements.append(Paragraph('Reporte de Asistencia', styles['Heading2']))
    elements.append(Paragraph(f'{empleado.nombre} {empleado.apellido} - DNI: {empleado.dni}', styles['Normal']))
    if desde or hasta:
        elements.append(Paragraph(f'Periodo: {desde or "Inicio"} a {hasta or "Hoy"}', styles['Normal']))
    elements.append(Spacer(1, 1*cm))
    total_horas = 0
    data = [['Fecha', 'Entrada', 'Salida', 'Horas']]
    for a in asistencias:
        entrada = a.hora_entrada.strftime('%H:%M') if a.hora_entrada else '-'
        salida = a.hora_salida.strftime('%H:%M') if a.hora_salida else '-'
        horas = '-'
        if a.hora_entrada and a.hora_salida:
            diff = a.hora_salida - a.hora_entrada
            h = diff.total_seconds() / 3600
            total_horas += h
            horas = f'{h:.1f}h'
        data.append([a.fecha.strftime('%d/%m/%Y'), entrada, salida, horas])
    data.append(['', '', 'TOTAL', f'{total_horas:.1f}h'])
    table = Table(data, colWidths=[4*cm, 3*cm, 3*cm, 3*cm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B4513')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('BACKGROUND', (0, 1), (-1, -2), colors.HexColor('#FFF8DC')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F5E6D3')),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#FFF8DC')]),
    ]))
    elements.append(table)
    doc.build(elements)
    buffer.seek(0)
    return send_file(buffer, as_attachment=True,
                     download_name=f'asistencia_{empleado.apellido}_{datetime.now().strftime("%Y%m%d")}.pdf',
                     mimetype='application/pdf')

@app.route('/api/asistencia/reporte/<int:empleado_id>/pdf')
@login_required
def descargar_reporte_asistencia(empleado_id):
    empleado = db.session.get(Empleado, empleado_id)
    if not empleado:
        abort(404)

    desde = request.args.get('desde')
    hasta = request.args.get('hasta')

    query = Asistencia.query.filter_by(empleado_id=empleado_id)
    if desde:
        query = query.filter(Asistencia.fecha >= desde)
    if hasta:
        query = query.filter(Asistencia.fecha <= hasta)
    asistencias = query.order_by(Asistencia.fecha).all()

    sucursal = Sucursal.query.first()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, topMargin=2*cm, bottomMargin=2*cm,
                            leftMargin=2*cm, rightMargin=2*cm)

    styles = getSampleStyleSheet()
    elements = []

    if sucursal and sucursal.logo:
        logo_path = os.path.join(app.config['UPLOAD_FOLDER'], sucursal.logo)
        if os.path.exists(logo_path):
            img = Image(logo_path, width=3*cm, height=3*cm)
            elements.append(img)

    title_style = ParagraphStyle('Title2', parent=styles['Title'], fontSize=16, alignment=TA_CENTER)
    elements.append(Paragraph(sucursal.nombre if sucursal else 'Time for Events', title_style))
    elements.append(Spacer(1, 0.5*cm))
    elements.append(Paragraph(f"Reporte de Asistencia - {empleado.nombre} {empleado.apellido}", styles['Heading2']))
    elements.append(Paragraph(f"DNI: {empleado.dni} | Legajo: {empleado.legajo or '-'}", styles['Normal']))
    if desde or hasta:
        elements.append(Paragraph(f"Período: {desde or 'Inicio'} a {hasta or 'Hoy'}", styles['Normal']))
    elements.append(Spacer(1, 1*cm))

    data = [['Fecha', 'Entrada', 'Salida', 'Estado']]
    for a in asistencias:
        data.append([
            a.fecha.strftime('%d/%m/%Y'),
            a.hora_entrada.strftime('%H:%M') if a.hora_entrada else '-',
            a.hora_salida.strftime('%H:%M') if a.hora_salida else '-',
            a.estado.capitalize()
        ])

        table = Table(data, colWidths=[3.2*cm, 2.5*cm, 2.5*cm, 2.3*cm, 2.5*cm])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#8B4513')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 10),
        ('BACKGROUND', (0, 1), (-1, -2), colors.HexColor('#FFF8DC')),
        ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#F5E6D3')),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, colors.HexColor('#FFF8DC')]),
    ]))
    elements.append(table)

    doc.build(elements)
    buffer.seek(0)

    return send_file(buffer, as_attachment=True,
                     download_name=f"asistencia_{empleado.apellido}_{datetime.now().strftime('%Y%m%d')}.pdf",
                     mimetype='application/pdf')

# ==================== QR INGRESO/SALIDA ====================

def _qr_con_logo(data, logo_path=None, box_size=10, border=4, fill_color="black", back_color="white"):
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=box_size, border=border)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color=fill_color, back_color=back_color).convert('RGBA')
    if logo_path and os.path.exists(logo_path):
        try:
            from PIL import Image
            logo = Image.open(logo_path).convert('RGBA')
            qr_w, qr_h = img.size
            max_size = int(qr_w * 0.22)
            logo.thumbnail((max_size, max_size), Image.LANCZOS)
            pad = 14
            bg = Image.new('RGBA', (logo.size[0] + pad*2, logo.size[1] + pad*2), 'white')
            pos_bg = ((qr_w - bg.size[0]) // 2, (qr_h - bg.size[1]) // 2)
            img.paste(bg, pos_bg)
            pos = ((qr_w - logo.size[0]) // 2, (qr_h - logo.size[1]) // 2)
            img.paste(logo, pos, mask=logo)
        except Exception:
            pass
    return img


def _qr_portal_estetico(data, logo_path=None, nombre_negocio=''):
    from PIL import Image, ImageDraw, ImageFont

    dark = (62, 39, 35)       # #3E2723
    accent = (139, 69, 19)    # #8B4513
    cream = (251, 246, 241)

    def font(size, bold=False):
        candidates = [
            "C:/Windows/Fonts/georgiab.ttf" if bold else "C:/Windows/Fonts/georgia.ttf",
            "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
            "C:/Windows/Fonts/segoeui.ttf",
        ]
        for fp in candidates:
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
        return ImageFont.load_default()

    # QR base (marrón sobre blanco, alta corrección)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=14, border=4)
    qr.add_data(data)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color=dark, back_color="white").convert('RGBA')
    qr_w, qr_h = qr_img.size

    # Logo grande y nítido en el centro (solo logo, sin texto)
    logo = None
    if logo_path and os.path.exists(logo_path):
        try:
            logo = Image.open(logo_path).convert('RGBA')
        except Exception:
            logo = None

    if logo:
        # Logo grande y legible en el centro (sin tapar demasiado para mantener escaneo)
        max_logo_w = int(qr_w * 0.34)
        max_logo_h = int(qr_h * 0.34)
        logo.thumbnail((max_logo_w, max_logo_h), Image.LANCZOS)
        pad = 12
        plaque_w = logo.size[0] + pad * 2
        plaque_h = logo.size[1] + pad * 2
        plaque = Image.new('RGBA', (plaque_w, plaque_h), (255, 255, 255, 255))
        pd = ImageDraw.Draw(plaque)
        pd.rectangle([0, 0, plaque_w-1, plaque_h-1], outline=(240, 235, 230), width=1)
        lx = (plaque_w - logo.size[0]) // 2
        ly = (plaque_h - logo.size[1]) // 2
        plaque.paste(logo, (lx, ly), mask=logo)
        px = (qr_w - plaque_w) // 2
        py = (qr_h - plaque_h) // 2
        qr_img.paste(plaque, (px, py), mask=plaque)

    # Tarjeta exterior con texto (sin URL)
    margin_x = 44
    top = 40
    bottom = 28
    W = qr_w + margin_x * 2
    # medir textos
    f_title = font(28, bold=True)
    f_sub = font(16, bold=False)
    dummy = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    title = "ESCANEA Y DESCUBRE"
    sub = "NUESTRA CARTA DIGITAL"
    bb1 = dummy.textbbox((0, 0), title, font=f_title)
    bb2 = dummy.textbbox((0, 0), sub, font=f_sub)
    title_h = bb1[3]-bb1[1]
    sub_h = bb2[3]-bb2[1]
    header_h = top + title_h + 10 + sub_h + 26
    H = header_h + qr_h + bottom + 20

    canvas = Image.new('RGB', (W, H), cream)
    draw = ImageDraw.Draw(canvas)

    # esquinas decorativas
    accent = (139, 69, 19)
    corner_len = 38
    corner_w = 4
    inset = 16
    draw.line([(inset, inset+corner_len), (inset, inset), (inset+corner_len, inset)], fill=accent, width=corner_w)
    draw.line([(W-inset-corner_len, inset), (W-inset, inset), (W-inset, inset+corner_len)], fill=accent, width=corner_w)
    draw.line([(inset, H-inset-corner_len), (inset, H-inset), (inset+corner_len, H-inset)], fill=accent, width=corner_w)
    draw.line([(W-inset-corner_len, H-inset), (W-inset, H-inset), (W-inset, H-inset-corner_len)], fill=accent, width=corner_w)

    # textos
    tw = bb1[2]-bb1[0]
    draw.text(((W-tw)//2, top), title, fill=dark, font=f_title)
    tw2 = bb2[2]-bb2[0]
    draw.text(((W-tw2)//2, top + title_h + 10), sub, fill=(93, 64, 55), font=f_sub)

    # QR
    qr_x = (W - qr_w) // 2
    qr_y = header_h
    frame_pad = 12
    draw.rounded_rectangle([qr_x-frame_pad, qr_y-frame_pad, qr_x+qr_w+frame_pad, qr_y+qr_h+frame_pad],
                           radius=14, fill="white", outline=(225, 210, 198), width=2)
    canvas.paste(qr_img.convert('RGB'), (qr_x, qr_y))

    buffer = io.BytesIO()
    canvas.save(buffer, format='PNG')
    buffer.seek(0)
    return base64.b64encode(buffer.getvalue()).decode()


@app.route('/api/qr-portal')
@login_required
def generar_qr_portal():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    url = (os.environ.get('TFE_PORTAL_URL') or 'https://t-e-f.onrender.com/portal').strip()
    # Logo fijo para el QR del portal (imagen provista)
    logo_path = os.path.join(app.root_path, 'static', 'img', 'qr_logo_portal.jpeg')
    if not os.path.exists(logo_path):
        sucursal = Sucursal.query.first()
        if sucursal and sucursal.logo:
            logo_path = os.path.join(app.config['UPLOAD_FOLDER'], sucursal.logo)
    img_base64 = _qr_portal_estetico(url, logo_path=logo_path, nombre_negocio='')
    return jsonify({'qr': f"data:image/png;base64,{img_base64}", 'url': url})

# ==================== MOVIMIENTOS ====================

@app.route('/movimientos')
@login_required
def movimientos():
    if current_user.rol != 'admin':
        return redirect(url_for('negocio_ahora'))

    sucursal_id = current_user.sucursal_id or 1
    proveedores = Proveedor.query.filter_by(sucursal_id=sucursal_id, activo=True).all()
    productos = Producto.query.filter_by(sucursal_id=sucursal_id, activo=True).all()
    return render_template('movimientos.html', proveedores=proveedores, productos=productos)


def _parse_fecha_mov(valor):
    if not valor:
        return datetime.now()
    if isinstance(valor, datetime):
        return valor
    txt = str(valor).strip()
    for fmt in ('%Y-%m-%dT%H:%M', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            dt = datetime.strptime(txt, fmt)
            if fmt == '%Y-%m-%d':
                now = datetime.now()
                return dt.replace(hour=now.hour, minute=now.minute, second=0, microsecond=0)
            return dt
        except Exception:
            continue
    return datetime.now()


@app.route('/api/movimientos')
@login_required
def api_movimientos():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    sucursal_id = current_user.sucursal_id or 1
    q = Movimiento.query.filter_by(sucursal_id=sucursal_id)

    tipo = (request.args.get('tipo') or '').strip().lower()
    if tipo in ('ingreso', 'egreso'):
        q = q.filter(Movimiento.tipo == tipo)

    categoria = (request.args.get('categoria') or '').strip()
    if categoria:
        q = q.filter(Movimiento.categoria == categoria)

    medio = (request.args.get('medio_pago') or '').strip()
    if medio:
        q = q.filter(Movimiento.medio_pago == medio)

    proveedor_id = (request.args.get('proveedor_id') or '').strip()
    if proveedor_id.isdigit():
        q = q.filter(Movimiento.proveedor_id == int(proveedor_id))

    buscar = (request.args.get('q') or '').strip()
    if buscar:
        like = f"%{buscar}%"
        q = q.filter(db.or_(
            Movimiento.descripcion.ilike(like),
            Movimiento.comprobante.ilike(like),
            Movimiento.categoria.ilike(like),
        ))

    desde = (request.args.get('desde') or '').strip()
    hasta = (request.args.get('hasta') or '').strip()
    try:
        if desde:
            q = q.filter(Movimiento.fecha >= datetime.strptime(desde, '%Y-%m-%d'))
        if hasta:
            q = q.filter(Movimiento.fecha < (datetime.strptime(hasta, '%Y-%m-%d') + timedelta(days=1)))
    except Exception:
        pass

    incluir_anulados = (request.args.get('incluir_anulados') or '').strip() == '1'
    if not incluir_anulados:
        q = q.filter((Movimiento.anulado == False) | (Movimiento.anulado == None))  # noqa: E712

    movimientos_lista = q.order_by(Movimiento.fecha.desc(), Movimiento.id.desc()).limit(300).all()

    # totales sobre el conjunto filtrado (sin anulados)
    base_totales = Movimiento.query.filter_by(sucursal_id=sucursal_id)
    if tipo in ('ingreso', 'egreso'):
        base_totales = base_totales.filter(Movimiento.tipo == tipo)
    if categoria:
        base_totales = base_totales.filter(Movimiento.categoria == categoria)
    if medio:
        base_totales = base_totales.filter(Movimiento.medio_pago == medio)
    if proveedor_id.isdigit():
        base_totales = base_totales.filter(Movimiento.proveedor_id == int(proveedor_id))
    if buscar:
        like = f"%{buscar}%"
        base_totales = base_totales.filter(db.or_(
            Movimiento.descripcion.ilike(like),
            Movimiento.comprobante.ilike(like),
            Movimiento.categoria.ilike(like),
        ))
    try:
        if desde:
            base_totales = base_totales.filter(Movimiento.fecha >= datetime.strptime(desde, '%Y-%m-%d'))
        if hasta:
            base_totales = base_totales.filter(Movimiento.fecha < (datetime.strptime(hasta, '%Y-%m-%d') + timedelta(days=1)))
    except Exception:
        pass
    base_totales = base_totales.filter((Movimiento.anulado == False) | (Movimiento.anulado == None))  # noqa: E712
    total_ingresos = base_totales.filter(Movimiento.tipo == 'ingreso').with_entities(db.func.coalesce(db.func.sum(Movimiento.monto), 0)).scalar() or 0
    total_egresos = base_totales.filter(Movimiento.tipo == 'egreso').with_entities(db.func.coalesce(db.func.sum(Movimiento.monto), 0)).scalar() or 0

    items = []
    for m in movimientos_lista:
        items.append({
            'id': m.id,
            'fecha': m.fecha.strftime('%d/%m/%Y %H:%M') if m.fecha else '',
            'fecha_iso': m.fecha.strftime('%Y-%m-%dT%H:%M') if m.fecha else '',
            'tipo': m.tipo,
            'categoria': m.categoria or '',
            'monto': float(m.monto or 0),
            'descripcion': m.descripcion or '',
            'proveedor': m.proveedor.nombre if m.proveedor else '',
            'proveedor_id': m.proveedor_id,
            'usuario': (m.usuario.username if m.usuario else ''),
            'medio_pago': m.medio_pago or 'efectivo',
            'comprobante': m.comprobante or '',
            'pedido_id': m.pedido_id,
            'anulado': bool(m.anulado),
            'anulado_motivo': m.anulado_motivo or '',
        })

    return jsonify({
        'success': True,
        'items': items,
        'totales': {
            'ingresos': float(total_ingresos),
            'egresos': float(total_egresos),
            'balance': float(total_ingresos) - float(total_egresos),
        }
    })


@app.route('/api/movimiento', methods=['POST'])
@login_required
def crear_movimiento():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Sin permisos'}), 403

    data = request.json or {}
    tipo = (data.get('tipo') or 'egreso').strip().lower()
    if tipo not in ('ingreso', 'egreso'):
        return jsonify({'success': False, 'error': 'Tipo inválido'}), 400
    try:
        monto = float(data.get('monto', 0) or 0)
    except Exception:
        monto = 0
    if monto <= 0:
        return jsonify({'success': False, 'error': 'El monto debe ser mayor a 0'}), 400

    proveedor_id = data.get('proveedor_id') or None
    if proveedor_id:
        try:
            proveedor_id = int(proveedor_id)
        except Exception:
            proveedor_id = None
    if proveedor_id:
        prov = db.session.get(Proveedor, proveedor_id)
        if not prov or prov.sucursal_id != (current_user.sucursal_id or 1):
            return jsonify({'success': False, 'error': 'Proveedor inválido'}), 400

    categoria = (data.get('categoria') or '').strip()[:50]
    if not categoria:
        categoria = 'venta' if tipo == 'ingreso' else 'compra'

    mov = Movimiento(
        sucursal_id=current_user.sucursal_id or 1,
        tipo=tipo,
        categoria=categoria,
        monto=monto,
        descripcion=(data.get('descripcion') or '').strip(),
        proveedor_id=proveedor_id,
        usuario_id=current_user.id,
        medio_pago=(data.get('medio_pago') or 'efectivo').strip()[:30] or 'efectivo',
        comprobante=(data.get('comprobante') or '').strip()[:120],
        fecha=_parse_fecha_mov(data.get('fecha')),
    )
    db.session.add(mov)

    if tipo == 'egreso' and data.get('producto_id'):
        try:
            prod_id = int(data.get('producto_id'))
            cantidad = float(data.get('cantidad', 0) or 0)
        except Exception:
            prod_id = None
            cantidad = 0
        if prod_id and cantidad > 0:
            prod = db.session.get(Producto, prod_id)
            if prod and prod.sucursal_id == (current_user.sucursal_id or 1):
                prod.stock = float(prod.stock or 0) - cantidad

    db.session.commit()
    return jsonify({'success': True, 'id': mov.id})


@app.route('/api/movimiento/<int:mov_id>/anular', methods=['POST'])
@login_required
def anular_movimiento(mov_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Sin permisos'}), 403
    mov = db.session.get(Movimiento, mov_id)
    if not mov or mov.sucursal_id != (current_user.sucursal_id or 1):
        return jsonify({'success': False, 'error': 'Movimiento no encontrado'}), 404
    if mov.anulado:
        return jsonify({'success': True})
    data = request.json or {}
    motivo = (data.get('motivo') or '').strip()[:255]
    mov.anulado = True
    mov.anulado_motivo = motivo or 'Anulado por el administrador'
    db.session.commit()
    return jsonify({'success': True})

# ==================== PRODUCTO STOCK INDEPENDIENTE ====================

@app.route('/api/producto-stock', methods=['GET'])
@login_required
def get_producto_stock():
    sucursal_id = current_user.sucursal_id or 1
    productos = ProductoStock.query.filter_by(sucursal_id=sucursal_id).order_by(ProductoStock.nombre).all()
    return jsonify([{
        'id': p.id, 'nombre': p.nombre, 'descripcion': p.descripcion,
        'cantidad': p.cantidad, 'unidad_medida': p.unidad_medida
    } for p in productos])

@app.route('/api/producto-stock', methods=['POST'])
@login_required
def crear_producto_stock():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    data = request.json
    producto = ProductoStock(
        sucursal_id=current_user.sucursal_id or 1,
        nombre=data.get('nombre', ''),
        descripcion=data.get('descripcion', ''),
        cantidad=float(data.get('cantidad', 0)),
        unidad_medida=data.get('unidad_medida', 'unidad')
    )
    db.session.add(producto)
    db.session.commit()
    return jsonify({'success': True, 'id': producto.id})

@app.route('/api/producto-stock/<int:producto_id>', methods=['PUT'])
@login_required
def editar_producto_stock(producto_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    producto = db.session.get(ProductoStock, producto_id)
    if producto:
        data = request.json
        producto.nombre = data.get('nombre', producto.nombre)
        producto.descripcion = data.get('descripcion', producto.descripcion)
        producto.cantidad = float(data.get('cantidad', producto.cantidad))
        producto.unidad_medida = data.get('unidad_medida', producto.unidad_medida)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/producto-stock/<int:producto_id>', methods=['DELETE'])
@login_required
def eliminar_producto_stock(producto_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    producto = db.session.get(ProductoStock, producto_id)
    if producto:
        db.session.delete(producto)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

# ==================== INVENTARIO ESTABLECIMIENTO ====================

@app.route('/api/inventario', methods=['GET'])
@login_required
def get_inventario():
    sucursal_id = current_user.sucursal_id or 1
    items = ProductoEstablecimiento.query.filter_by(sucursal_id=sucursal_id).order_by(ProductoEstablecimiento.nombre).all()
    return jsonify([{
        'id': i.id, 'nombre': i.nombre, 'categoria': i.categoria, 'serie': i.serie,
        'cantidad': i.cantidad, 'descripcion': i.descripcion
    } for i in items])

@app.route('/api/inventario', methods=['POST'])
@login_required
def crear_inventario():
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    data = request.json
    item = ProductoEstablecimiento(
        sucursal_id=current_user.sucursal_id or 1,
        nombre=data.get('nombre', ''),
        categoria=data.get('categoria', ''),
        serie=data.get('serie', ''),
        cantidad=float(data.get('cantidad', 0)),
        descripcion=data.get('descripcion', '')
    )
    db.session.add(item)
    db.session.commit()
    return jsonify({'success': True, 'id': item.id})

@app.route('/api/inventario/<int:item_id>', methods=['PUT'])
@login_required
def editar_inventario(item_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    item = db.session.get(ProductoEstablecimiento, item_id)
    if item:
        data = request.json
        item.nombre = data.get('nombre', item.nombre)
        item.categoria = data.get('categoria', item.categoria)
        item.serie = data.get('serie', item.serie)
        item.cantidad = float(data.get('cantidad', item.cantidad))
        item.descripcion = data.get('descripcion', item.descripcion)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/inventario/<int:item_id>', methods=['DELETE'])
@login_required
def eliminar_inventario(item_id):
    if current_user.rol != 'admin':
        return jsonify({'success': False}), 403
    item = db.session.get(ProductoEstablecimiento, item_id)
    if item:
        db.session.delete(item)
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

# ==================== RESERVAS ====================

@app.route('/api/reserva', methods=['POST'])
@login_required
def crear_reserva():
    data = request.json
    sucursal_id = current_user.sucursal_id or 1

    reserva = Reserva(
        sucursal_id=sucursal_id, nombre=data.get('nombre', ''),
        apellido=data.get('apellido', ''), dni=data.get('dni', ''),
        telefono=data.get('telefono', ''),
        fecha=datetime.strptime(data.get('fecha', ''), '%Y-%m-%d').date(),
        hora=data.get('hora', ''), cantidad_personas=int(data.get('cantidad_personas', 1)),
        notas=data.get('notas', '')
    )
    db.session.add(reserva)
    db.session.commit()

    usuarios = Usuario.query.filter_by(activo=True).all()
    for u in usuarios:
        notif = Notificacion(
            usuario_id=u.id, titulo='Nueva Reserva',
            mensaje=f"{reserva.nombre} {reserva.apellido} - {reserva.fecha.strftime('%d/%m/%Y')} a las {reserva.hora} - {reserva.cantidad_personas} personas",
            tipo='reserva'
        )
        db.session.add(notif)
    db.session.commit()

    try:
        _mail_reserva_async({
            'nombre': reserva.nombre, 'apellido': reserva.apellido, 'dni': reserva.dni,
            'telefono': reserva.telefono, 'fecha': reserva.fecha.strftime('%d/%m/%Y'),
            'hora': reserva.hora, 'personas': reserva.cantidad_personas, 'notas': reserva.notas
        }, origen='Admin')
    except Exception:
        pass

    return jsonify({'success': True})

@app.route('/api/reservas')
@login_required
def get_reservas():
    hoy = date.today()
    reservas = Reserva.query.filter(Reserva.fecha >= hoy - timedelta(days=1)).order_by(Reserva.fecha).all()
    return jsonify([{
        'id': r.id, 'nombre': r.nombre, 'apellido': r.apellido, 'dni': r.dni,
        'telefono': r.telefono, 'fecha': r.fecha.strftime('%Y-%m-%d'),
        'hora': r.hora, 'cantidad_personas': r.cantidad_personas,
        'estado': r.estado, 'notas': r.notas
    } for r in reservas])

@app.route('/api/reserva/<int:reserva_id>/confirmar', methods=['POST'])
@login_required
def confirmar_reserva(reserva_id):
    reserva = db.session.get(Reserva, reserva_id)
    if reserva:
        reserva.estado = 'confirmada'
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

@app.route('/api/reserva/<int:reserva_id>/cancelar', methods=['POST'])
@login_required
def cancelar_reserva(reserva_id):
    reserva = db.session.get(Reserva, reserva_id)
    if reserva:
        reserva.estado = 'cancelada'
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404

# ==================== EMAIL ====================
print('[TFE] build con notificaciones por mail activo', flush=True)

def _parse_mail_from(value, default_email):
    value = (value or '').strip()
    if '<' in value and '>' in value:
        name = value.split('<', 1)[0].strip().strip('"')
        email = value.split('<', 1)[1].split('>', 1)[0].strip()
        return {'name': name or 'Time for Events', 'email': email or default_email}
    if value:
        return {'name': 'Time for Events', 'email': value}
    return {'name': 'Time for Events', 'email': default_email}


def _enviar_mail_notificacion(asunto, cuerpo):
    # Envia un mail de notificacion. No rompe el flujo si falla o no esta configurado.
    destino = (os.environ.get('TFE_NOTIFY_EMAIL') or 'timeforeventstfe@gmail.com').strip()
    host = (os.environ.get('TFE_SMTP_HOST') or 'smtp.gmail.com').strip()
    port = int(os.environ.get('TFE_SMTP_PORT') or '587')
    user = (os.environ.get('TFE_SMTP_USER') or '').strip()
    password = (os.environ.get('TFE_SMTP_PASS') or '').replace(' ', '').strip()
    remitente = (os.environ.get('TFE_SMTP_FROM') or os.environ.get('TFE_MAIL_FROM') or user or destino).strip()
    resend_key = (os.environ.get('TFE_RESEND_API_KEY') or '').strip()
    brevo_key = (os.environ.get('TFE_BREVO_API_KEY') or '').strip()

    # Opcion 1: Brevo por HTTPS (permite enviar a cualquier correo; requiere remitente verificado en Brevo)
    if brevo_key:
        try:
            import json as _json
            from urllib.request import Request, urlopen
            from urllib.error import HTTPError
            sender = _parse_mail_from(remitente, default_email=destino)
            payload = _json.dumps({
                'sender': sender,
                'to': [{'email': destino}],
                'subject': asunto,
                'textContent': cuerpo,
            }).encode('utf-8')
            req = Request('https://api.brevo.com/v3/smtp/email', data=payload, method='POST')
            req.add_header('api-key', brevo_key)
            req.add_header('Content-Type', 'application/json')
            req.add_header('Accept', 'application/json')
            req.add_header('User-Agent', 'TimeForEvents/1.0')
            try:
                with urlopen(req, timeout=20) as resp:
                    resp.read()
            except HTTPError as he:
                detail = ''
                try:
                    detail = he.read().decode('utf-8', errors='ignore')
                except Exception:
                    pass
                raise Exception(f'HTTP {he.code}: {detail or he.reason}')
            print(f'[MAIL] enviado (Brevo) a {destino}: {asunto}', flush=True)
            return True
        except Exception as e:
            print(f'[MAIL] error (Brevo): {e}', flush=True)
            return False

    # Opcion 2: Resend por HTTPS (funciona en Render; en modo prueba solo envia al correo dueño de la cuenta)
    if resend_key:
        try:
            import json as _json
            from urllib.request import Request, urlopen
            from urllib.error import HTTPError
            payload = _json.dumps({
                'from': remitente or 'Time for Events <onboarding@resend.dev>',
                'to': [destino],
                'subject': asunto,
                'text': cuerpo,
            }).encode('utf-8')
            req = Request('https://api.resend.com/emails', data=payload, method='POST')
            req.add_header('Authorization', f'Bearer {resend_key}')
            req.add_header('Content-Type', 'application/json')
            req.add_header('Accept', 'application/json')
            req.add_header('User-Agent', 'TimeForEvents/1.0')
            try:
                with urlopen(req, timeout=20) as resp:
                    resp.read()
            except HTTPError as he:
                detail = ''
                try:
                    detail = he.read().decode('utf-8', errors='ignore')
                except Exception:
                    pass
                raise Exception(f'HTTP {he.code}: {detail or he.reason}')
            print(f'[MAIL] enviado (Resend) a {destino}: {asunto}', flush=True)
            return True
        except Exception as e:
            print(f'[MAIL] error (Resend): {e}', flush=True)
            return False

    # Opcion 3: SMTP
    if not user or not password:
        print('[MAIL] omitido (falta TFE_BREVO_API_KEY / TFE_RESEND_API_KEY / o TFE_SMTP_USER+TFE_SMTP_PASS)', flush=True)
        return False

    try:
        from email.message import EmailMessage
        import smtplib
        import socket

        msg = EmailMessage()
        msg['Subject'] = asunto
        msg['From'] = remitente
        msg['To'] = destino
        msg.set_content(cuerpo)

        # Forzar IPv4 (Render a veces no tiene salida IPv6 y da Network is unreachable)
        orig_getaddrinfo = socket.getaddrinfo
        def _ipv4_getaddrinfo(*a, **kw):
            res = orig_getaddrinfo(*a, **kw)
            v4 = [r for r in res if r[0] == socket.AF_INET]
            return v4 or res
        socket.getaddrinfo = _ipv4_getaddrinfo
        try:
            if port == 465:
                with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
                    smtp.login(user, password)
                    smtp.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=20) as smtp:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                    smtp.login(user, password)
                    smtp.send_message(msg)
        finally:
            socket.getaddrinfo = orig_getaddrinfo

        print(f'[MAIL] enviado a {destino}: {asunto}', flush=True)
        return True
    except Exception as e:
        print(f'[MAIL] error: {e}', flush=True)
        return False


def _mail_reserva_async(reserva, origen='Portal'):
    def _run():
        nombre = (str(reserva.get('nombre','') or '') + ' ' + str(reserva.get('apellido','') or '')).strip()
        cuerpo = (
            f"Nueva reserva ({origen})\n\n"
            f"Nombre: {nombre}\n"
            f"DNI: {reserva.get('dni','')}\n"
            f"Telefono: {reserva.get('telefono','')}\n"
            f"Fecha: {reserva.get('fecha','')}\n"
            f"Hora: {reserva.get('hora','')}\n"
            f"Personas: {reserva.get('personas','')}\n"
            f"Notas: {reserva.get('notas','')}\n"
        )
        _enviar_mail_notificacion(f"Nueva reserva - {nombre} {reserva.get('fecha','')} {reserva.get('hora','')}", cuerpo)
    threading.Thread(target=_run, daemon=True).start()


def _mail_registro_cliente_async(cliente, origen='Portal'):
    def _run():
        nombre = (str(cliente.get('nombre','') or '') + ' ' + str(cliente.get('apellido','') or '')).strip()
        cuerpo = (
            f"Nuevo cliente registrado ({origen})\n\n"
            f"Nombre: {nombre}\n"
            f"DNI: {cliente.get('dni','')}\n"
            f"Telefono/WhatsApp: {cliente.get('telefono','')}\n"
            f"Nacimiento: {cliente.get('nacimiento','') or cliente.get('fecha_nacimiento','')}\n"
            f"Disponibilidad: {cliente.get('horario','')}\n"
        )
        _enviar_mail_notificacion(f"Nuevo cliente registrado - {nombre}", cuerpo)
    threading.Thread(target=_run, daemon=True).start()


# ==================== NOTIFICACIONES ====================

@app.route('/api/notificaciones')
@login_required
def get_notificaciones():
    notifs = Notificacion.query.filter_by(usuario_id=current_user.id).order_by(Notificacion.created_at.desc()).limit(50).all()
    result = [{
        'id': n.id, 'titulo': n.titulo, 'mensaje': n.mensaje,
        'leida': n.leida, 'tipo': n.tipo,
        'fecha': n.created_at.strftime('%d/%m %H:%M')
    } for n in notifs]

    # Reservas nuevas desde Google Sheets (cubre reservas hechas en Render/portal)
    try:
        import tfe_sheets
        nuevas = tfe_sheets.listar_reservas(use_cache=False, only_unread=True)
        vistos = set()
        for r in nuevas:
            row = r.get('_row')
            if not row or row in vistos:
                continue
            vistos.add(row)
            nombre = (str(r.get('Nombre','') or '') + ' ' + str(r.get('Apellido','') or '')).strip()
            fecha = str(r.get('Fecha de la reserva','') or '')
            hora = str(r.get('Hora de la reserva','') or '')
            personas = str(r.get('Cantidad de personas','') or '')
            mensaje = f"{nombre} - {fecha} {hora} - {personas} personas".strip(' -')
            # evitar duplicado si ya hay notif local con mismo mensaje
            if any((x.get('tipo') == 'reserva' and x.get('mensaje') == mensaje) for x in result):
                continue
            result.insert(0, {
                'id': f"sheetres-{row}",
                'titulo': 'Nueva reserva (portal)',
                'mensaje': mensaje,
                'leida': False,
                'tipo': 'reserva_sheet',
                'fecha': fecha or 'Ahora'
            })
    except Exception:
        pass

    return jsonify(result)

@app.route('/api/notificacion/<notif_id>/leer', methods=['POST'])
@login_required
def marcar_leida(notif_id):
    # notificacion sintetica de reserva en Sheets
    if isinstance(notif_id, str) and notif_id.startswith('sheetres-'):
        try:
            import tfe_sheets
            row = int(notif_id.split('-', 1)[1])
            tfe_sheets.marcar_reserva_leida(row)
            return jsonify({'success': True})
        except Exception as e:
            return jsonify({'success': False, 'error': str(e)}), 400
    try:
        nid = int(notif_id)
    except Exception:
        return jsonify({'success': False}), 404
    notif = db.session.get(Notificacion, nid)
    if notif:
        notif.leida = True
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False}), 404


@app.route('/api/notificaciones/leer-todas', methods=['POST'])
@login_required
def marcar_todas_leidas():
    Notificacion.query.filter_by(usuario_id=current_user.id, leida=False).update({'leida': True})
    db.session.commit()
    try:
        import tfe_sheets
        tfe_sheets.marcar_todas_las_reservas_leidas()
    except Exception:
        pass
    return jsonify({'success': True})


# ==================== PORTAL CLIENTES ====================

PORTAL_MODE = (os.environ.get('TFE_PORTAL_MODE') or '').strip().lower() in ('1', 'true', 'portal', 'solo-portal')
_portal_cache = {'data': None, 'ts': 0.0}
_portal_cache_lock = threading.Lock()
_PORTAL_CACHE_TTL = int(os.environ.get('TFE_PORTAL_CACHE_TTL', '60'))


def build_portal_payload():
    """Construye el payload del portal (carta + sucursal) desde la BD local."""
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
    # dedup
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


def _portal_sync_safe(motivo=''):
    """Exporta carta/sucursal a Drive para el portal online. Nunca rompe el guardado local."""
    try:
        import portal_sync
        with app.app_context():
            data = build_portal_payload()
        portal_sync.export_portal_data(app, app.config['UPLOAD_FOLDER'], data=data)
        print(f"[PORTAL SYNC] OK ({motivo})")
    except Exception as e:
        print(f"[PORTAL SYNC] omitido ({motivo}): {e}")


class _PortalSucursal:
    """Wrapper para que el template del portal pueda leer datos desde JSON (modo portal)."""
    def __init__(self, data):
        d = data or {}
        self.nombre = d.get('nombre', '')
        self.direccion = d.get('direccion', '')
        self.telefono = d.get('telefono', '')
        self.email = d.get('email', '')
        self.logo = d.get('logo', '')
        self.resena = d.get('resena', '')
        self.horarios = d.get('horarios', '{}')
        self.horario_apertura = d.get('horario_apertura', '08:00')
        self.horario_cierre = d.get('horario_cierre', '22:00')
        self.redes_sociales = json.dumps(d.get('redes_sociales') or {})
        self.mostrar_facebook = d.get('mostrar_facebook', True)
        self.mostrar_instagram = d.get('mostrar_instagram', True)
        self.mostrar_twitter = d.get('mostrar_twitter', True)
        self.mostrar_email = d.get('mostrar_email', True)


def _portal_data_cached(force=False):
    import portal_sync
    now = time.time()
    with _portal_cache_lock:
        if not force and _portal_cache['data'] is not None and (now - _portal_cache['ts']) < _PORTAL_CACHE_TTL:
            return _portal_cache['data']
    data = portal_sync.load_portal_data(force=force)
    if data is not None:
        # asegurar imagenes en cache local
        try:
            portal_sync.ensure_portal_images(data, app.config['UPLOAD_FOLDER'])
        except Exception as e:
            print(f"[PORTAL] no se pudieron bajar imagenes: {e}")
        with _portal_cache_lock:
            _portal_cache['data'] = data
            _portal_cache['ts'] = time.time()
        return data
    with _portal_cache_lock:
        return _portal_cache['data']

def agrupar_horarios(horarios):
    dias = [('lunes', 'Lunes'), ('martes', 'Martes'), ('miercoles', 'Miércoles'),
            ('jueves', 'Jueves'), ('viernes', 'Viernes'), ('sabado', 'Sábado'),
            ('domingo', 'Domingo')]
    grupos = []
    for key, etiqueta in dias:
        h = (horarios or {}).get(key)
        if not h:
            continue
        firma = (h.get('abierto'), h.get('apertura'), h.get('cierre'))
        if grupos and grupos[-1]['firma'] == firma:
            grupos[-1]['dias'].append(etiqueta)
        else:
            grupos.append({'dias': [etiqueta], 'firma': firma})
    resultado = []
    for g in grupos:
        dias_g = g['dias']
        if len(dias_g) == 1:
            rango = dias_g[0]
        elif len(dias_g) == 2:
            rango = dias_g[0] + ' y ' + dias_g[1]
        else:
            rango = dias_g[0] + ' a ' + dias_g[-1]
        abierto, apertura, cierre = g['firma']
        if abierto:
            resultado.append(rango + ': ' + str(apertura or '') + ' - ' + str(cierre or ''))
        else:
            resultado.append(rango + ': Cerrado')
    return resultado

PORTAL_SESSION_KEY = 'portal_suscriptor'


def _portal_suscriptor():
    """Datos del suscriptor logueado en el portal (o None)."""
    data = session.get(PORTAL_SESSION_KEY)
    if isinstance(data, dict) and data.get('dni'):
        return data
    return None


def _portal_payload():
    if request.is_json:
        return request.get_json(silent=True) or {}
    return request.form.to_dict() or (request.get_json(silent=True) or {})


@app.route('/portal')
def portal_clientes():
    # Modo portal (Render): lee carta/sucursal desde Google Drive (sincronizado desde el admin local)
    if PORTAL_MODE:
        data = _portal_data_cached()
        if data:
            sucursal = _PortalSucursal(data.get('sucursal'))
            menu = data.get('menu') or []
            horarios_agrupados = data.get('horarios_agrupados') or []
            return render_template('clientes/portal.html', sucursal=sucursal, menu=menu,
                                   horarios_agrupados=horarios_agrupados,
                                   suscriptor=_portal_suscriptor())
        # si no hay datos en Drive todavía, caer a DB local como respaldo

    sucursal = Sucursal.query.first()
    horarios_agrupados = []
    if sucursal and sucursal.horarios:
        try:
            horarios_agrupados = agrupar_horarios(json.loads(sucursal.horarios))
        except Exception:
            horarios_agrupados = []
    categorias = CategoriaProducto.query.filter_by(sucursal_id=sucursal.id if sucursal else 1, activa=True).order_by(CategoriaProducto.orden).all()
    menu = []
    for cat in categorias:
        productos = Producto.query.filter_by(categoria_id=cat.id, activo=True).all()
        menu.append({
            'id': cat.id,
            'nombre': cat.nombre,
            'productos': [{
                'id': p.id,
                'nombre': p.nombre,
                'descripcion': p.descripcion,
                'precio': p.precio,
                'imagen': p.imagen,
            } for p in productos]
        })

    return render_template('clientes/portal.html', sucursal=sucursal, menu=menu,
                           horarios_agrupados=horarios_agrupados,
                           suscriptor=_portal_suscriptor())

@app.route('/portal/registro', methods=['POST'])
def portal_registro():
    data = _portal_payload()
    try:
        import tfe_sheets
        suscriptor = tfe_sheets.registrar_suscriptor(data)
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc) or 'No se pudo crear la cuenta.'}), 400
    session[PORTAL_SESSION_KEY] = suscriptor
    try:
        _mail_registro_cliente_async(suscriptor, origen='Portal')
    except Exception:
        pass
    return jsonify({
        'success': True,
        'suscriptor': suscriptor,
        'mensaje': '¡Registro completado! Ya podés reservar tu mesa.',
    })


@app.route('/portal/login', methods=['POST'])
def portal_login():
    data = _portal_payload()
    try:
        import tfe_sheets
        suscriptor = tfe_sheets.login_suscriptor(data.get('nombre'), data.get('dni'))
    except Exception as exc:
        return jsonify({'success': False, 'error': str(exc) or 'No se pudo iniciar sesión.'}), 400
    session[PORTAL_SESSION_KEY] = suscriptor
    return jsonify({
        'success': True,
        'suscriptor': suscriptor,
        'mensaje': 'Sesión iniciada.',
    })


@app.route('/portal/logout', methods=['GET', 'POST'])
def portal_logout():
    session.pop(PORTAL_SESSION_KEY, None)
    return jsonify({'success': True})


@app.route('/api/portal/sync', methods=['POST'])
@login_required
def portal_sync_manual():
    if current_user.rol != 'admin':
        return jsonify({'success': False, 'error': 'Sin permiso'}), 403
    try:
        import portal_sync
        payload = build_portal_payload()
        data = portal_sync.export_portal_data(app, app.config['UPLOAD_FOLDER'], data=payload)
        return jsonify({'success': True, 'exported_at': data.get('exported_at'), 'productos': sum(len(c.get('productos', [])) for c in data.get('menu', [])), 'imagenes': len(data.get('imagenes', []))})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/portal/mis-reservas')
def portal_mis_reservas():
    suscriptor = _portal_suscriptor()
    if not suscriptor:
        return jsonify({
            'success': False,
            'requiere_login': True,
            'error': 'Ingresá para ver tus reservas.',
        }), 401
    try:
        import tfe_sheets
        reservas = tfe_sheets.listar_reservas_futuras(suscriptor.get('dni'))
    except Exception:
        return jsonify({
            'success': False,
            'error': 'No pudimos leer tus reservas. Probá de nuevo en unos segundos.',
        }), 500
    return jsonify({'success': True, 'reservas': reservas})


def _portal_reserva_local(data, solicitante):
    """Respaldo en SQLite si Google Sheets no responde al reservar."""
    try:
        fecha = datetime.strptime(str(data.get('fecha', '')), '%Y-%m-%d').date()
        hora = str(data.get('hora', '')).strip()
        personas = int(data.get('personas') or data.get('cantidad_personas') or 0)
        nombre = str(solicitante.get('nombre', '') or '').strip()
        apellido = str(solicitante.get('apellido', '') or '').strip()
        dni = str(solicitante.get('dni', '') or '').strip()
        telefono = str(solicitante.get('telefono', '') or '').strip()
        if not (nombre and apellido and dni and telefono and hora):
            return None
        if not (1 <= personas <= 30):
            return None
        sucursal = Sucursal.query.first()
        reserva = Reserva(
            sucursal_id=sucursal.id if sucursal else 1,
            nombre=nombre, apellido=apellido, dni=dni, telefono=telefono,
            fecha=fecha, hora=hora, cantidad_personas=personas,
            notas=str(data.get('notas', '') or '').strip()[:300],
        )
        db.session.add(reserva)
        db.session.commit()
        return {
            'fecha': fecha.strftime('%d/%m/%Y'),
            'hora': hora,
            'personas': personas,
            'notas': reserva.notas,
            'nombre': nombre,
            'apellido': apellido,
            'dni': dni,
            'telefono': telefono,
            'estado': 'Pendiente',
        }
    except Exception:
        db.session.rollback()
        return None


def _notificar_reserva_portal(reserva):
    try:
        usuarios = Usuario.query.filter_by(activo=True).all()
        for u in usuarios:
            db.session.add(Notificacion(
                usuario_id=u.id, titulo='Nueva Reserva (Portal)',
                mensaje=(
                    "%s %s - %s a las %s - %s personas" % (
                        reserva.get('nombre', ''), reserva.get('apellido', ''),
                        reserva.get('fecha', ''), reserva.get('hora', ''),
                        reserva.get('personas', ''),
                    )
                ),
                tipo='reserva',
            ))
        db.session.commit()
    except Exception:
        db.session.rollback()


@app.route('/portal/reserva', methods=['POST'])
def portal_reserva():
    data = request.get_json(silent=True) or {}
    suscriptor = _portal_suscriptor()
    solicitante = suscriptor or {
        'nombre': data.get('nombre', ''),
        'apellido': data.get('apellido', ''),
        'dni': data.get('dni', ''),
        'telefono': data.get('telefono', ''),
    }

    tfe_sheets = None
    tfe_error = ()
    try:
        import tfe_sheets
        tfe_error = tfe_sheets.TfeError
    except Exception:
        pass

    reserva = None
    if tfe_sheets is not None:
        try:
            reserva = tfe_sheets.crear_reserva(
                data, solicitante, reservado_por='Portal'
            )
        except tfe_error as exc:
            return jsonify({'success': False, 'error': str(exc)}), 400
        except Exception:
            reserva = None

    if reserva is None:
        reserva = _portal_reserva_local(data, solicitante)
        if reserva is None:
            return jsonify({
                'success': False,
                'error': 'No se pudo guardar la reserva. Probá de nuevo.',
            }), 500

    _notificar_reserva_portal(reserva)
    try:
        _mail_reserva_async(reserva, origen='Portal')
    except Exception:
        pass
    return jsonify({'success': True, 'reserva': reserva})

@app.route('/api/actividad-empleado/<int:empleado_id>')
@login_required
def get_actividad_empleado(empleado_id):
    actividades = ActividadEmpleado.query.filter_by(empleado_id=empleado_id)\
        .order_by(ActividadEmpleado.fecha.desc()).limit(50).all()
    return jsonify([{
        'id': a.id, 'accion': a.accion, 'detalles': a.detalles,
        'fecha': a.fecha.strftime('%d/%m %H:%M')
    } for a in actividades])

# ==================== INICIALIZACIÓN ====================

def init_db():
    with app.app_context():
        db.create_all()
        for _stmt in (
            "ALTER TABLE sucursal ADD COLUMN facebook VARCHAR(200) DEFAULT ''",
            "ALTER TABLE sucursal ADD COLUMN instagram VARCHAR(200) DEFAULT ''",
            "ALTER TABLE sucursal ADD COLUMN resena TEXT DEFAULT ''",
            "ALTER TABLE sucursal ADD COLUMN horarios TEXT DEFAULT '{}'",
            "ALTER TABLE pedido ADD COLUMN entregado BOOLEAN DEFAULT 0",
            "ALTER TABLE pedido ADD COLUMN fecha_entrega DATETIME",
            "ALTER TABLE contacto_agenda ADD COLUMN grupo_id INTEGER",
            "ALTER TABLE mesa ADD COLUMN forma_data TEXT DEFAULT ''",
            "ALTER TABLE mesa ADD COLUMN rotacion REAL DEFAULT 0",
            "ALTER TABLE movimiento ADD COLUMN medio_pago VARCHAR(30) DEFAULT 'efectivo'",
            "ALTER TABLE movimiento ADD COLUMN comprobante VARCHAR(120) DEFAULT ''",
            "ALTER TABLE movimiento ADD COLUMN pedido_id INTEGER",
            "ALTER TABLE movimiento ADD COLUMN anulado BOOLEAN DEFAULT 0",
            "ALTER TABLE movimiento ADD COLUMN anulado_motivo VARCHAR(255) DEFAULT ''",
        ):
            try:
                db.session.execute(text(_stmt))
                db.session.commit()
            except Exception:
                db.session.rollback()
        # Migracion: los grupos de contactos pasan a ser entidad (tabla grupo).
        # En una base recien creada por create_all() no existe la columna
        # 'grupo' (vieja, texto): la migracion solo aplica si la tabla la tiene.
        _columnas = [row[1] for row in db.session.execute(
            text("PRAGMA table_info(contacto_agenda)")).fetchall()]
        if 'grupo' in _columnas:
            for _fila in db.session.execute(
                text("SELECT id, sucursal_id, grupo FROM contacto_agenda "
                     "WHERE grupo IS NOT NULL AND TRIM(grupo) <> ''")
            ).fetchall():
                _nombre = str(_fila.grupo).strip()
                _g = Grupo.query.filter_by(nombre=_nombre).first()
                if not _g:
                    _g = Grupo(sucursal_id=_fila.sucursal_id, nombre=_nombre)
                    db.session.add(_g)
                    db.session.flush()
                _c = db.session.get(ContactoAgenda, _fila.id)
                if _c is not None:
                    _c.grupo_id = _g.id
            db.session.commit()
        if not Sucursal.query.first():
            suc = Sucursal(nombre='Time for Events', direccion='Calle Principal 123',
                           telefono='+54 11 1234-5678')
            db.session.add(suc)
            db.session.flush()

            admin_user = Usuario(username='admin', rol='admin', sucursal_id=suc.id)
            admin_user.set_password('admin123')
            db.session.add(admin_user)

            cat1 = CategoriaProducto(sucursal_id=suc.id, nombre='Café y Té', orden=1)
            cat2 = CategoriaProducto(sucursal_id=suc.id, nombre='Promociones', orden=2)
            cat3 = CategoriaProducto(sucursal_id=suc.id, nombre='Bebidas Frías', orden=3)
            cat4 = CategoriaProducto(sucursal_id=suc.id, nombre='Comida', orden=4)
            db.session.add_all([cat1, cat2, cat3, cat4])
            db.session.flush()

            productos = [
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Café Simple', precio=500, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Café Doble', precio=700, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Cortado', precio=550, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Lagrima', precio=600, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Cappuccino', precio=800, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Té Negro', precio=450, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Té Verde', precio=450, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat1.id, nombre='Té de Manzanilla', precio=500, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat2.id, nombre='Promo Café + Medialuna', precio=900, stock=50),
                Producto(sucursal_id=suc.id, categoria_id=cat2.id, nombre='Promo Desayuno Completo', precio=1500, stock=30),
                Producto(sucursal_id=suc.id, categoria_id=cat3.id, nombre='Jugo de Naranja', precio=700, stock=50),
                Producto(sucursal_id=suc.id, categoria_id=cat3.id, nombre='Agua sin Gas', precio=400, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat3.id, nombre='Agua con Gas', precio=450, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat3.id, nombre='Limonada', precio=650, stock=50),
                Producto(sucursal_id=suc.id, categoria_id=cat4.id, nombre='Medialuna', precio=350, stock=100),
                Producto(sucursal_id=suc.id, categoria_id=cat4.id, nombre='Croissant', precio=400, stock=80),
                Producto(sucursal_id=suc.id, categoria_id=cat4.id, nombre='Tostado', precio=600, stock=60),
                Producto(sucursal_id=suc.id, categoria_id=cat4.id, nombre='Chipá (6 u.)', precio=500, stock=40),
            ]
            db.session.add_all(productos)

            mesa1 = Mesa(sucursal_id=suc.id, numero=1, capacidad=2, pos_x=50, pos_y=50,
                         sillas=json.dumps([{'id': 'A', 'x': -30, 'y': 0}, {'id': 'B', 'x': 30, 'y': 0}]))
            mesa2 = Mesa(sucursal_id=suc.id, numero=2, capacidad=4, pos_x=200, pos_y=50,
                         sillas=json.dumps([{'id': 'A', 'x': -40, 'y': -25}, {'id': 'B', 'x': 40, 'y': -25},
                                           {'id': 'C', 'x': -40, 'y': 25}, {'id': 'D', 'x': 40, 'y': 25}]))
            mesa3 = Mesa(sucursal_id=suc.id, numero=3, capacidad=4, pos_x=50, pos_y=200,
                         sillas=json.dumps([{'id': 'A', 'x': -40, 'y': -25}, {'id': 'B', 'x': 40, 'y': -25},
                                           {'id': 'C', 'x': -40, 'y': 25}, {'id': 'D', 'x': 40, 'y': 25}]))
            mesa4 = Mesa(sucursal_id=suc.id, numero=4, capacidad=6, pos_x=200, pos_y=200,
                         sillas=json.dumps([{'id': 'A', 'x': -50, 'y': -30}, {'id': 'B', 'x': 0, 'y': -30},
                                           {'id': 'C', 'x': 50, 'y': -30}, {'id': 'D', 'x': -50, 'y': 30},
                                           {'id': 'E', 'x': 0, 'y': 30}, {'id': 'F', 'x': 50, 'y': 30}]))
            mesa5 = Mesa(sucursal_id=suc.id, numero=5, capacidad=2, pos_x=400, pos_y=50,
                         sillas=json.dumps([{'id': 'A', 'x': -30, 'y': 0}, {'id': 'B', 'x': 30, 'y': 0}]))
            db.session.add_all([mesa1, mesa2, mesa3, mesa4, mesa5])

            prov1 = Proveedor(sucursal_id=suc.id, nombre='Cafés del Sur', razon_social='Cafés del Sur SRL',
                              cuit='30-71234567-9', telefono='+54 11 5555-1234', email='info@caferissur.com')
            prov2 = Proveedor(sucursal_id=suc.id, nombre='Lácteos Frescos', razon_social='Lácteos Frescos SA',
                              cuit='30-79876543-2', telefono='+54 11 5555-5678', email='ventas@lacteosfrescos.com')
            db.session.add_all([prov1, prov2])

            db.session.commit()
            print("Base de datos inicializada con datos de ejemplo.")

if __name__ == '__main__':
    init_db()
    # En uso real conviene debug apagado: evita el recargador automatico (que
    # reinicia el servidor y corta las conexiones) y el depurador expuesto.
    # Para desarrollo se puede activar con: set TFE_DEBUG=1
    _debug = (os.environ.get('TFE_DEBUG', '') or os.environ.get('CAFETERIA_DEBUG', '')).strip().lower() in ('1', 'true', 'si', 'sí')

    # En local usa 5050; en Render (u otro PaaS) la plataforma asigna PORT y
    # hay que escuchar en ese si no, el health check nunca conecta.
    try:
        _puerto = int(os.environ.get('PORT') or 5050)
    except (TypeError, ValueError):
        _puerto = 5050

    # Evita dos instancias peleando por el mismo puerto: en Windows dos
    # procesos pueden escuchar 5050 a la vez y los pedidos terminan cayendo en
    # el proceso equivocado (páginas que "no conectan" hasta apretar F5).
    def _puerto_en_uso(port):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.settimeout(1)
        try:
            return probe.connect_ex(('127.0.0.1', port)) == 0
        finally:
            probe.close()

    if _puerto_en_uso(_puerto):
        print('Ya hay una instancia de Time for Events usando el puerto %d.' % _puerto)
        print('Cerrá esa ventana o terminá el proceso antes de iniciar otra.')
        raise SystemExit(1)

    # Precalentar la cache de la planilla en segundo plano: así la primera
    # visita a Reservas no tiene que esperar la conexión con Google.
    def _precalentar_planilla():
        try:
            import tfe_sheets
            tfe_sheets.listar_reservas()
            tfe_sheets.listar_suscriptores()
        except Exception:
            pass

    threading.Thread(target=_precalentar_planilla, daemon=True).start()

    if _debug:
        app.run(debug=True, host='0.0.0.0', port=_puerto, threaded=True)
    else:
        try:
            from waitress import serve
        except ImportError:
            # Sin waitress, al menos activamos keep-alive en el servidor de
            # Flask para no abrir una conexión nueva por cada request (eso
            # agotaba los puertos efímeros de Windows y causaba "no conecta").
            from werkzeug.serving import WSGIRequestHandler

            class _KeepAliveHandler(WSGIRequestHandler):
                protocol_version = 'HTTP/1.1'

            print('Time for Events escuchando en http://0.0.0.0:%d' % _puerto)
            app.run(host='0.0.0.0', port=_puerto, threaded=True,
                    use_reloader=False, request_handler=_KeepAliveHandler)
        else:
            print('Time for Events escuchando en http://0.0.0.0:%d (waitress)' % _puerto)
            serve(app, host='0.0.0.0', port=_puerto, threads=16,
                  connection_limit=200, channel_timeout=60)