import math
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from flask import Flask, abort, flash, g, jsonify, make_response, render_template, request, session, redirect, url_for
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('GOMAS_SECRET_KEY') or secrets.token_hex(32)
app.config['DATABASE'] = os.environ.get('GOMAS_DB_PATH') or Path(app.root_path) / 'gomas_gomez.db'
VIGENCIA_CODIGO_ACCESO = 24 * 60 * 60

# ==========================================
# CONEXIÓN POR SOLICITUD Y AUDITORÍA
# ==========================================
class ConexionBaseDatos:
    @property
    def conexion(self):
        if 'db' not in g:
            g.db = sqlite3.connect(app.config['DATABASE'])
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON")
        return g.db

@app.teardown_appcontext
def cerrar_conexion(_error):
    db = g.pop('db', None)
    if db is not None:
        db.close()

def registrar_auditoria(cursor, usuario_rol, accion, detalles):
    cursor.execute("""
        INSERT INTO bitacora_auditoria (fecha, usuario_rol, accion, detalles)
        VALUES (datetime('now', 'localtime'), ?, ?, ?)
    """, (usuario_rol, accion, detalles))

# ==========================================
# PATRÓN STRATEGY: CÁLCULO DE URGENCIA Y FLEXIBILIDAD DE STOCK (RF-07)
# ==========================================
NOMBRES_MESES = {
    0: "Estable todo el año",
    1: "Enero", 2: "Febrero", 3: "Marzo", 4: "Abril",
    5: "Mayo", 6: "Junio", 7: "Julio", 8: "Agosto",
    9: "Septiembre", 10: "Octubre", 11: "Noviembre", 12: "Diciembre"
}

class EstrategiaLeadTimeLargo:
    def calcular_umbral_efectivo(self, umbral_base):
        return umbral_base

    def calcular_urgencia(self, lead_time_dias, umbral_efectivo):
        if lead_time_dias >= 14:
            return f"CRÍTICA (Estrategia: Lead Time Largo · Umbral {umbral_efectivo} u.)"
        elif lead_time_dias >= 7:
            return f"MEDIA (Estrategia: Lead Time Moderado · Umbral {umbral_efectivo} u.)"
        return f"INFORMATIVA (Estrategia: Flujo Estándar · Umbral {umbral_efectivo} u.)"

class EstrategiaTemporadaAlta:
    def __init__(self, nombre_mes):
        self.nombre_mes = nombre_mes

    def calcular_umbral_efectivo(self, umbral_base):
        # Menor flexibilidad ante bajo stock durante el mes de temporada alta del SKU (+50% de resguardo)
        return max(umbral_base + 1, math.ceil(umbral_base * 1.5))

    def calcular_urgencia(self, lead_time_dias, umbral_efectivo):
        return f"CRÍTICA (Estrategia: Temporada Alta {self.nombre_mes} · Umbral estricto {umbral_efectivo} u.)"

class EvaluadorUrgencia:
    def __init__(self, estrategia):
        self.estrategia = estrategia

    def evaluar(self, lead_time_dias, umbral_base):
        umbral_efectivo = self.estrategia.calcular_umbral_efectivo(umbral_base)
        urgencia = self.estrategia.calcular_urgencia(lead_time_dias, umbral_efectivo)
        return umbral_efectivo, urgencia

PERMISOS_VISUALIZACION = {
    "Cajero": ["Cajero", "Bodega"],
    "Bodega": ["Bodega", "Cajero"],
    "Admin": ["Admin", "Cajero", "Bodega"],
    "Gerente": ["Gerente", "Admin", "Cajero", "Bodega"]
}

def verificar_acceso_vista(modulo_destino):
    if 'rol' not in session:
        return None
    rol_usuario = session['rol']
    if modulo_destino not in PERMISOS_VISUALIZACION.get(rol_usuario, []):
        return "DENEGADO"
    return "EDITAR" if rol_usuario == modulo_destino else "SOLO_LECTURA"

# ==========================================
# INICIALIZACIÓN DE BASE DE DATOS
# ==========================================
def init_db():
    db = ConexionBaseDatos().conexion
    cursor = db.execute("BEGIN IMMEDIATE")
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario TEXT UNIQUE,
            password TEXT,
            rol TEXT,
            sucursal TEXT,
            ruta TEXT,
            version_clave INTEGER NOT NULL DEFAULT 0
        )
    """)

    columnas = {columna['name'] for columna in cursor.execute("PRAGMA table_info(usuarios)")}
    if 'version_clave' not in columnas:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN version_clave INTEGER NOT NULL DEFAULT 0")
        usuarios = cursor.execute("SELECT id, password FROM usuarios WHERE password IS NOT NULL").fetchall()
        for usuario in usuarios:
            cursor.execute("UPDATE usuarios SET password = ? WHERE id = ?",
                           (generate_password_hash(usuario['password']), usuario['id']))

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS inventario_sucursales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT,
            nombre TEXT,
            proveedor TEXT,
            lead_time_dias INTEGER DEFAULT 5,
            precio REAL,
            sucursal TEXT,
            stock INTEGER,
            umbral INTEGER,
            t_alt INTEGER NOT NULL DEFAULT 0 CHECK (t_alt BETWEEN 0 AND 12),
            UNIQUE(sku, sucursal)
        )
    """)
    columnas_inv = {columna['name'] for columna in cursor.execute("PRAGMA table_info(inventario_sucursales)")}
    if 't_alt' not in columnas_inv:
        cursor.execute("ALTER TABLE inventario_sucursales ADD COLUMN t_alt INTEGER NOT NULL DEFAULT 0")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ordenes_compra (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sucursal TEXT,
            proveedor TEXT,
            sku TEXT,
            nombre_producto TEXT,
            cantidad INTEGER,
            precio_unitario REAL,
            estado TEXT,
            fecha TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS reservas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT,
            sucursal TEXT,
            sucursal_origen TEXT,
            cliente TEXT,
            cantidad INTEGER,
            estado TEXT,
            fecha_expiracion TEXT
        )
    """)
    columnas_reservas = {columna['name'] for columna in cursor.execute("PRAGMA table_info(reservas)")}
    if 'sucursal_origen' not in columnas_reservas:
        cursor.execute("ALTER TABLE reservas ADD COLUMN sucursal_origen TEXT")
        cursor.execute("UPDATE reservas SET sucursal_origen = sucursal WHERE sucursal_origen IS NULL")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS bitacora_auditoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT,
            usuario_rol TEXT,
            accion TEXT,
            detalles TEXT
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS solicitudes_clave (
            id INTEGER PRIMARY KEY,
            usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
            estado TEXT NOT NULL DEFAULT 'PENDIENTE'
                CHECK (estado IN ('PENDIENTE', 'APROBADA', 'RECHAZADA')),
            fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            gestionada_por INTEGER REFERENCES usuarios(id),
            fecha_gestion TEXT
        )
    """)
    cursor.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS solicitud_clave_pendiente
        ON solicitudes_clave (usuario_id) WHERE estado = 'PENDIENTE'
    """)
    columnas_solicitudes = {columna['name'] for columna in cursor.execute("PRAGMA table_info(solicitudes_clave)")}
    if 'inicio_atencion' not in columnas_solicitudes:
        cursor.execute("ALTER TABLE solicitudes_clave ADD COLUMN inicio_atencion TEXT")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS activaciones_clave (
            usuario_id INTEGER PRIMARY KEY REFERENCES usuarios(id),
            solicitud_id INTEGER REFERENCES solicitudes_clave(id),
            codigo_hash TEXT NOT NULL,
            vence INTEGER NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tickets_soporte (
            id INTEGER PRIMARY KEY,
            seguimiento TEXT NOT NULL UNIQUE,
            usuario TEXT NOT NULL,
            motivo TEXT NOT NULL,
            estado TEXT NOT NULL DEFAULT 'ABIERTO'
                CHECK (estado IN ('ABIERTO', 'EN_ATENCION', 'RESUELTO')),
            fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
            actualizado TEXT,
            gestionado_por INTEGER REFERENCES usuarios(id)
        )
    """)

    if cursor.execute("SELECT 1 FROM usuarios LIMIT 1").fetchone():
        db.commit()
        return
    
    # Usuarios iniciales por defecto
    usuarios_iniciales = [
        ("cajero_maipu", "1234", "Cajero", "Maipú", "vista_cajero"),
        ("cajero_puente", "1234", "Cajero", "Puente Alto", "vista_cajero"),
        ("cajero_florida", "1234", "Cajero", "La Florida", "vista_cajero"),
        ("bodega_maipu", "1234", "Bodega", "Maipú", "vista_bodeguero"),
        ("bodega_puente", "1234", "Bodega", "Puente Alto", "vista_bodeguero"),
        ("bodega_florida", "1234", "Bodega", "La Florida", "vista_bodeguero"),
        ("admin", "1234", "Admin", "Central", "vista_admin"),
        ("gerente", "1234", "Gerente", "Central", "vista_gerente")
    ]
    cursor.executemany(
        "INSERT INTO usuarios (usuario, password, rol, sucursal, ruta) VALUES (?, ?, ?, ?, ?)",
        [(usuario, generate_password_hash(clave), rol, sucursal, ruta)
         for usuario, clave, rol, sucursal, ruta in usuarios_iniciales]
    )

    sucursales = ["Maipú", "Puente Alto", "La Florida"]
    # (sku, nombre, proveedor, lead_time_dias, precio, umbral, t_alt)
    # t_alt: 0 = flujo estable todo el año; 1..12 = mes del año en temporada alta
    catalogo_base = [
        ("CUA-100", "Cuaderno Universitario 100h Gomas Gómez", "Torre Chile", 5, 2490.0, 10, 3),
        ("LIB-BEST", "Novela Bestseller Ed. 2026", "Editorial Zig-Zag", 14, 15990.0, 5, 12),
        ("PAC-RES", "Resma Papel Bond A4 500h", "CMPC Papeles", 5, 5490.0, 10, 0),
        ("FILOS-490", "Ética para Amador (Pocket)", "Editorial Planeta", 10, 9990.0, 6, 3),
        ("LAP-012", "Set Lápices Grafito HB x12", "Faber-Castell", 7, 3290.0, 12, 2),
        ("IMP-300", "Impresora Multifuncional Wi-Fi", "Epson Chile", 21, 149990.0, 4, 0),
        ("MOCH-ESC", "Mochila Escolar Ergonómica 28L", "Head Chile", 14, 29990.0, 6, 2),
        ("CALC-570", "Calculadora Científica FX-570LA", "Casio Latinoamérica", 15, 24990.0, 5, 3),
        ("AGE-2027", "Agenda Ejecutiva Diaria 2027", "Rhein Chile", 7, 11990.0, 8, 12),
        ("DEST-PAS", "Pack Destacadores Pastel x6", "Stabilo", 6, 6490.0, 10, 0),
        ("DIC-ING", "Diccionario Pocket Inglés-Español", "Oxford University Press", 12, 12990.0, 5, 3),
        ("ACU-PRO", "Set Acuarelas Profesionales 24 Colores", "Arteza", 10, 18990.0, 4, 12),
        ("CAR-ARC", "Archivador Oficio Lomo Ancho", "Torre Chile", 4, 3490.0, 15, 0),
        ("LIT-INF", "Cuentos Ilustrados Clásicos (Tapa Dura)", "Penguin Random House", 14, 16990.0, 5, 12),
        ("PEG-BAR", "Adhesivo en Barra No Tóxico 40g x3", "Pritt Henkel", 5, 4290.0, 12, 2),
        ("TON-105", "Tóner Láser Negro Alto Rendimiento", "HP Inc. Chile", 18, 45990.0, 3, 0)
    ]
    
    stocks_ejemplo = {
        "Maipú":       [2, 5, 12, 8, 15, 2,  9, 6, 10, 18, 7, 5, 22, 6, 14, 4],
        "Puente Alto": [15, 3, 0, 0, 10, 5,  4, 8, 14, 12, 2, 7, 19, 8, 16, 1],
        "La Florida":  [0, 2, 8, 8,  0, 0, 11, 3,  6, 15, 9, 2, 16, 3,  5, 5]
    }
    
    for suc in sucursales:
        for idx_prod, prod in enumerate(catalogo_base):
            stk = stocks_ejemplo[suc][idx_prod]
            cursor.execute("""
                INSERT INTO inventario_sucursales (sku, nombre, proveedor, lead_time_dias, precio, sucursal, stock, umbral, t_alt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (prod[0], prod[1], prod[2], prod[3], prod[4], suc, stk, prod[5], prod[6]))
            
    fecha_pasada = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    fecha_futura = (datetime.now() + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    
    cursor.execute("INSERT INTO reservas (sku, sucursal, sucursal_origen, cliente, cantidad, estado, fecha_expiracion) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   ("CUA-100", "Puente Alto", "Maipú", "Juan Pérez", 5, "ACTIVA", fecha_pasada))
    cursor.execute("INSERT INTO reservas (sku, sucursal, sucursal_origen, cliente, cantidad, estado, fecha_expiracion) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   ("LIB-BEST", "Maipú", "La Florida", "María González", 1, "ACTIVA", fecha_futura))

    cursor.execute("""
        INSERT INTO ordenes_compra (sucursal, proveedor, sku, nombre_producto, cantidad, precio_unitario, estado, fecha) 
        VALUES ('Maipú', 'CMPC Papeles', 'PAC-RES', 'Resma Papel Bond A4 500h', 50, 2000.0, 'APROBADA - EN TRÁNSITO', datetime('now', 'localtime'))
    """)

    registrar_auditoria(cursor, "Sistema", "INICIALIZACION", "Base de datos Gomas Gómez inicializada correctamente.")
    db.commit()

with app.app_context():
    init_db()

# ==========================================
# RUTAS DE VISTAS Y AUTENTICACIÓN
# ==========================================
def iniciar_sesion(cursor, usuario):
    session.clear()
    session['usuario_id'] = usuario['id']
    session['version_clave'] = usuario['version_clave']
    session['usuario'] = usuario['usuario']
    session['rol'] = usuario['rol']
    session['sucursal'] = usuario['sucursal']
    registrar_auditoria(cursor, f"{usuario['rol']} ({usuario['sucursal']})", 'INICIO_SESION',
                        f"Acceso exitoso de '{usuario['usuario']}'.")
    return redirect(url_for(usuario['ruta']))

def hash_codigo(codigo):
    return sha256(codigo.encode()).hexdigest()

def sin_cache(respuesta):
    respuesta.headers['Cache-Control'] = 'no-store'
    return respuesta

def obtener_activacion(db, usuario_id):
    return db.execute("""
        SELECT u.*, a.codigo_hash, a.vence, a.solicitud_id
        FROM activaciones_clave a JOIN usuarios u ON u.id = a.usuario_id
        WHERE u.id = ?
    """, (usuario_id,)).fetchone()

@app.route('/', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        usuario = request.form.get('usuario', '').strip().lower()
        password = request.form.get('password', '').strip()

        db = ConexionBaseDatos().conexion
        cursor = db.cursor()
        cursor.execute("""
            SELECT u.*, a.codigo_hash, a.vence FROM usuarios u
            LEFT JOIN activaciones_clave a ON a.usuario_id = u.id
            WHERE u.usuario = ?
        """, (usuario,))
        user_row = cursor.fetchone()

        if user_row and user_row['codigo_hash'] is not None:
            if (len(password) == 32 and user_row['vence'] > time.time()
                    and secrets.compare_digest(user_row['codigo_hash'], hash_codigo(password))):
                session.clear()
                session['activacion'] = {'usuario_id': user_row['id'], 'version': user_row['version_clave'],
                                         'csrf': secrets.token_urlsafe(32)}
                return redirect(url_for('definir_password'), code=303)
        elif user_row and user_row['password'] and check_password_hash(user_row['password'], password):
            respuesta = iniciar_sesion(cursor, user_row)
            db.commit()
            return respuesta
        error = 'Credenciales inválidas o código de acceso vencido.'

    return render_template('login.html', error=error)

@app.route('/definir-password', methods=['GET', 'POST'])
def definir_password():
    pendiente = session.get('activacion')
    if not pendiente:
        return redirect(url_for('login'))
    db = ConexionBaseDatos().conexion
    error = None

    with db:
        if request.method == 'POST':
            db.execute("BEGIN IMMEDIATE")
        usuario = obtener_activacion(db, pendiente['usuario_id'])
        if usuario is None or usuario['vence'] <= time.time() or usuario['version_clave'] != pendiente['version']:
            session.pop('activacion', None)
            flash('El código ya no está vigente. Usa el código más reciente o contacta a Administración.', 'error')
            return redirect(url_for('login'), code=303)

        if request.method == 'POST':
            if not secrets.compare_digest(pendiente['csrf'].encode(), request.form.get('csrf', '').encode()):
                abort(403)
            clave_ingresada = request.form.get('clave', '')
            confirmacion = request.form.get('confirmacion', '')
            clave = clave_ingresada.strip()
            if not 8 <= len(clave) <= 128:
                error = 'Ingresa una contraseña de 8 a 128 caracteres.'
            elif clave_ingresada != confirmacion:
                error = 'Las contraseñas deben coincidir.'
            elif usuario['password'] and check_password_hash(usuario['password'], clave):
                error = 'Elige una contraseña distinta de la anterior.'
            else:
                cursor = db.execute("""
                    UPDATE usuarios SET password = ?, version_clave = version_clave + 1 WHERE id = ?
                """, (generate_password_hash(clave), usuario['id']))
                db.execute("DELETE FROM activaciones_clave WHERE usuario_id = ?", (usuario['id'],))
                detalle = f"Contraseña definida por '{usuario['usuario']}'."
                if usuario['solicitud_id'] is not None:
                    detalle += f" Solicitud #{usuario['solicitud_id']}."
                registrar_auditoria(cursor, f"{usuario['rol']} ({usuario['sucursal']})", 'CLAVE_ACTIVADA', detalle)
                actualizado = dict(usuario, version_clave=usuario['version_clave'] + 1)
                return iniciar_sesion(cursor, actualizado)
    return sin_cache(make_response(render_template('definir_password.html', error=error, csrf=pendiente['csrf'])))

@app.before_request
def validar_sesion():
    if 'activacion' in session and request.endpoint not in {'login', 'logout', 'definir_password', 'static'}:
        if request.path.startswith('/api/'):
            return jsonify(success=False, message='Primero debes definir tu contraseña.'), 401
        return redirect(url_for('definir_password'))
    if 'rol' in session:
        usuario = ConexionBaseDatos().conexion.execute(
            "SELECT version_clave FROM usuarios WHERE id = ?", (session.get('usuario_id'),)
        ).fetchone()
        if usuario is None or usuario['version_clave'] != session.get('version_clave'):
            session.clear()

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

def redirigir_a_inicio_rol():
    rol = session.get('rol')
    rutas_map = {"Cajero": "vista_cajero", "Bodega": "vista_bodeguero", "Admin": "vista_admin", "Gerente": "vista_gerente"}
    return redirect(url_for(rutas_map.get(rol, 'login')))

@app.route('/cajero')
def vista_cajero():
    modo = verificar_acceso_vista('Cajero')
    if not modo: return redirect(url_for('login'))
    if modo == "DENEGADO": return redirigir_a_inicio_rol()
    embed = request.args.get('embed', 'false') == 'true'
    return render_template('cajero.html', usuario=session['usuario'], rol=session['rol'], sucursal=session['sucursal'], readonly=(modo == "SOLO_LECTURA"), embed=embed)

@app.route('/bodeguero')
def vista_bodeguero():
    modo = verificar_acceso_vista('Bodega')
    if not modo: return redirect(url_for('login'))
    if modo == "DENEGADO": return redirigir_a_inicio_rol()
    embed = request.args.get('embed', 'false') == 'true'
    return render_template('bodeguero.html', usuario=session['usuario'], rol=session['rol'], sucursal=session['sucursal'], readonly=(modo == "SOLO_LECTURA"), embed=embed)

@app.route('/admin')
def vista_admin():
    modo = verificar_acceso_vista('Admin')
    if not modo: return redirect(url_for('login'))
    if modo == "DENEGADO": return redirigir_a_inicio_rol()
    embed = request.args.get('embed', 'false') == 'true'
    resumen = None
    if modo == 'EDITAR':
        session.setdefault('csrf_accesos', secrets.token_urlsafe(32))
        resumen = ConexionBaseDatos().conexion.execute("""
            SELECT (SELECT COUNT(*) FROM solicitudes_clave WHERE estado = 'PENDIENTE') AS solicitudes,
                   (SELECT COUNT(*) FROM tickets_soporte WHERE estado != 'RESUELTO') AS tickets
        """).fetchone()
    return render_template('admin.html', usuario=session['usuario'], rol=session['rol'], sucursal=session['sucursal'],
                           readonly=(modo == "SOLO_LECTURA"), embed=embed, resumen=resumen)

@app.route('/gerente')
def vista_gerente():
    modo = verificar_acceso_vista('Gerente')
    if not modo: return redirect(url_for('login'))
    if modo == "DENEGADO": return redirigir_a_inicio_rol()
    embed = request.args.get('embed', 'false') == 'true'
    return render_template('gerente.html', usuario=session['usuario'], rol=session['rol'], sucursal=session['sucursal'], readonly=(modo == "SOLO_LECTURA"), embed=embed)

@app.get('/soporte')
def vista_soporte():
    return render_template('soporte.html')

@app.get('/admin/accesos')
def vista_admin_accesos():
    if 'rol' not in session:
        return redirect(url_for('login'))
    if session['rol'] != 'Admin':
        abort(403)
    session.setdefault('csrf_accesos', secrets.token_urlsafe(32))

    db = ConexionBaseDatos().conexion
    solicitudes = db.execute("""
        SELECT s.id, s.estado, s.fecha, s.inicio_atencion, u.usuario, u.rol, u.sucursal
        FROM solicitudes_clave s JOIN usuarios u ON u.id = s.usuario_id
        WHERE s.estado = 'PENDIENTE'
        ORDER BY s.id DESC
    """).fetchall()
    tickets = db.execute("""
        SELECT id, usuario, motivo, estado, fecha FROM tickets_soporte
        ORDER BY estado = 'RESUELTO', id DESC
    """).fetchall()
    activaciones = db.execute("""
        SELECT u.id, u.usuario, u.version_clave, a.solicitud_id, a.vence <= ? AS vencido
        FROM activaciones_clave a JOIN usuarios u ON u.id = a.usuario_id
        ORDER BY u.usuario
    """, (time.time(),)).fetchall()
    return sin_cache(make_response(render_template('admin_accesos.html', solicitudes=solicitudes,
                                                   tickets=tickets, activaciones=activaciones)))

def gestion_accesos_autorizada(recibido):
    token = session.get('csrf_accesos')
    return session.get('rol') == 'Admin' and token and secrets.compare_digest(token.encode(), recibido.encode())

def autorizar_gestion_accesos():
    if not gestion_accesos_autorizada(request.form.get('csrf', '')):
        abort(403)

def verificar_clave_admin(db, clave):
    admin = db.execute("""
        SELECT password FROM usuarios WHERE id = ? AND rol = 'Admin' AND version_clave = ?
    """, (session['usuario_id'], session['version_clave'])).fetchone()
    return admin and admin['password'] and check_password_hash(admin['password'], clave)

def emitir_codigo_acceso(db, usuario_id, solicitud_id=None):
    codigo = secrets.token_urlsafe(24)
    db.execute("""
        INSERT INTO activaciones_clave (usuario_id, solicitud_id, codigo_hash, vence)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(usuario_id) DO UPDATE SET
            solicitud_id = excluded.solicitud_id, codigo_hash = excluded.codigo_hash, vence = excluded.vence
    """, (usuario_id, solicitud_id, hash_codigo(codigo), int(time.time()) + VIGENCIA_CODIGO_ACCESO))
    db.execute("UPDATE usuarios SET version_clave = version_clave + 1 WHERE id = ?", (usuario_id,))
    return codigo

def mostrar_codigo_acceso(usuario, codigo):
    return sin_cache(make_response(render_template('codigo_acceso.html', usuario=usuario, codigo=codigo)))

@app.post('/admin/accesos/solicitudes/<int:solicitud_id>')
def gestionar_solicitud_clave(solicitud_id):
    autorizar_gestion_accesos()
    decision = request.form.get('decision')
    identidad_verificada = request.form.get('identidad_verificada') == 'si'
    clave_admin = request.form.get('clave_admin', '').strip()

    if decision not in {'atender', 'resetear', 'rechazar'}:
        abort(400)
    if decision == 'resetear' and not identidad_verificada:
        flash('Confirma la verificación presencial antes de resetear la contraseña.', 'error')
        return redirect(url_for('vista_admin_accesos'), code=303)

    db = ConexionBaseDatos().conexion
    with db:
        db.execute("BEGIN IMMEDIATE")
        if decision != 'atender' and not verificar_clave_admin(db, clave_admin):
            flash('La contraseña del administrador es incorrecta.', 'error')
            return redirect(url_for('vista_admin_accesos'), code=303)
        solicitud = db.execute("""
            SELECT s.usuario_id, u.usuario, s.inicio_atencion FROM solicitudes_clave s
            JOIN usuarios u ON u.id = s.usuario_id
            WHERE s.id = ? AND s.estado = 'PENDIENTE'
        """, (solicitud_id,)).fetchone()
        if solicitud is None:
            flash('La solicitud ya fue gestionada o no existe.', 'error')
            return redirect(url_for('vista_admin_accesos'), code=303)

        referencia = f"Solicitud #{solicitud_id} de '{solicitud['usuario']}'."
        actor = f"Admin ({session['usuario']})"
        if decision == 'atender':
            if solicitud['inicio_atencion'] is None:
                cursor = db.execute("""
                    UPDATE solicitudes_clave SET inicio_atencion = datetime('now', 'localtime') WHERE id = ?
                """, (solicitud_id,))
                registrar_auditoria(cursor, actor, 'SOLICITUD_CLAVE_EN_ATENCION', referencia)
            flash('Solicitud en atención.', 'success')
            return redirect(url_for('vista_admin_accesos'), code=303)

        resetear = decision == 'resetear'
        estado = 'APROBADA' if resetear else 'RECHAZADA'
        cursor = db.execute("""
            UPDATE solicitudes_clave
            SET estado = ?, gestionada_por = ?, fecha_gestion = datetime('now', 'localtime')
            WHERE id = ?
        """, (estado, session['usuario_id'], solicitud_id))
        if resetear:
            codigo = emitir_codigo_acceso(db, solicitud['usuario_id'], solicitud_id)
            registrar_auditoria(cursor, actor, 'CLAVE_RESETEADA',
                                f'{referencia} Identidad verificada. Código emitido para envío al correo personal registrado.')
            return mostrar_codigo_acceso(solicitud['usuario'], codigo)
        registrar_auditoria(cursor, actor, 'CAMBIO_CLAVE_RECHAZADO', referencia)
    flash('Solicitud rechazada.', 'success')
    return redirect(url_for('vista_admin_accesos'), code=303)

@app.post('/admin/accesos/activaciones/<int:usuario_id>/reemitir')
def reemitir_codigo_acceso(usuario_id):
    autorizar_gestion_accesos()
    db = ConexionBaseDatos().conexion
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not verificar_clave_admin(db, request.form.get('clave_admin', '').strip()):
            flash('La contraseña del administrador es incorrecta.', 'error')
            return redirect(url_for('vista_admin_accesos'), code=303)
        usuario = obtener_activacion(db, usuario_id)
        if usuario is None or str(usuario['version_clave']) != request.form.get('version'):
            flash('La activación ya se completó o se emitió otro código. Actualiza la lista.', 'error')
            return redirect(url_for('vista_admin_accesos'), code=303)
        codigo = emitir_codigo_acceso(db, usuario_id, usuario['solicitud_id'])
        detalle = f"Código reemitido para '{usuario['usuario']}'."
        if usuario['solicitud_id'] is not None:
            detalle += f" Solicitud #{usuario['solicitud_id']}."
        registrar_auditoria(db.cursor(), f"Admin ({session['usuario']})", 'CODIGO_ACCESO_REEMITIDO', detalle)
        return mostrar_codigo_acceso(usuario['usuario'], codigo)

@app.post('/admin/accesos/tickets/<int:ticket_id>')
def gestionar_ticket(ticket_id):
    autorizar_gestion_accesos()
    db = ConexionBaseDatos().conexion
    nuevo_estado = request.form.get('estado')
    anterior = {'EN_ATENCION': 'ABIERTO', 'RESUELTO': 'EN_ATENCION'}.get(nuevo_estado)
    if anterior is None:
        abort(400)

    with db:
        cursor = db.execute("""
            UPDATE tickets_soporte
            SET estado = ?, actualizado = datetime('now', 'localtime'), gestionado_por = ?
            WHERE id = ? AND estado = ?
        """, (nuevo_estado, session['usuario_id'], ticket_id, anterior))
        if cursor.rowcount == 0:
            flash('El ticket ya cambió de estado o no existe.', 'error')
        else:
            registrar_auditoria(cursor, f"Admin ({session['usuario']})", 'TICKET_SOPORTE_ACTUALIZADO',
                                f"Ticket #{ticket_id}: {anterior} → {nuevo_estado}.")
            flash(f'Ticket #{ticket_id} actualizado.', 'success')
    return redirect(url_for('vista_admin_accesos'), code=303)

# ==========================================
# APIS REST
# ==========================================
def datos_json():
    datos = request.get_json(silent=True)
    return datos if isinstance(datos, dict) else {}

def texto_json(datos, campo):
    valor = datos.get(campo)
    return valor.strip() if isinstance(valor, str) else ''

@app.route('/api/recuperar-password', methods=['POST'])
def recuperar_password():
    usuario = texto_json(datos_json(), 'usuario').lower()
    if not 1 <= len(usuario) <= 80:
        return jsonify(success=False, message='Ingresa un usuario de hasta 80 caracteres.'), 400
    db = ConexionBaseDatos().conexion
    with db:
        cursor = db.execute("""
            INSERT INTO solicitudes_clave (usuario_id)
            SELECT u.id FROM usuarios u WHERE u.usuario = ?
            AND NOT EXISTS (SELECT 1 FROM activaciones_clave a WHERE a.usuario_id = u.id)
            ON CONFLICT(usuario_id) WHERE estado = 'PENDIENTE' DO NOTHING
        """, (usuario,))
        if cursor.rowcount:
            registrar_auditoria(cursor, 'Sistema (Recuperación)', 'SOLICITUD_CAMBIO_CLAVE',
                                f"Solicitud #{cursor.lastrowid} de '{usuario}'. Pendiente de validación y envío a correo personal.")
    return jsonify(success=True, message=(
        'Si el usuario pertenece al directorio, la solicitud quedará pendiente. '
        'Tras validar tu identidad, Administración enviará el código de activación a tu correo personal registrado en la empresa.'
    )), 202

@app.route('/api/soporte-tecnico', methods=['POST'])
def soporte_tecnico():
    datos = datos_json()
    usuario = texto_json(datos, 'usuario')
    motivo = texto_json(datos, 'motivo')
    if not 1 <= len(usuario) <= 80 or not 1 <= len(motivo) <= 1000:
        return jsonify(success=False, message='Ingresa tu nombre o usuario y un motivo de hasta 1000 caracteres.'), 400

    seguimiento = secrets.token_hex(12)
    db = ConexionBaseDatos().conexion
    with db:
        cursor = db.execute("""
            INSERT INTO tickets_soporte (usuario, motivo, seguimiento) VALUES (?, ?, ?)
        """, (usuario, motivo, seguimiento))
        ticket_id = cursor.lastrowid
        registrar_auditoria(cursor, f"Soporte Técnico ({usuario})", "TICKET_SOPORTE_CREADO",
                            f"Ticket #{ticket_id} [ABIERTO]. Incidente reportado: {motivo}")
    return jsonify(success=True, id=ticket_id, seguimiento=seguimiento, message='Ticket registrado.'), 201

@app.post('/api/soporte-tecnico/estado')
def estado_ticket_soporte():
    seguimiento = texto_json(datos_json(), 'seguimiento').lower()
    if len(seguimiento) != 24:
        return jsonify(success=False, message='Ingresa un código de seguimiento de 24 caracteres.'), 400
    ticket = ConexionBaseDatos().conexion.execute("""
        SELECT id, estado, fecha, actualizado FROM tickets_soporte WHERE seguimiento = ?
    """, (seguimiento,)).fetchone()
    if ticket is None:
        return jsonify(success=False, message='No encontramos un ticket con ese código.'), 404
    return jsonify(success=True, **dict(ticket))

@app.route('/api/usuarios/crear', methods=['POST'])
def crear_usuario():
    if not gestion_accesos_autorizada(request.headers.get('X-CSRF-Token', '')):
        return jsonify(success=False, message='Se requiere una sesión de administrador válida.'), 403
    datos = datos_json()
    usuario = texto_json(datos, 'nuevo_usuario').lower()
    rol = texto_json(datos, 'nuevo_rol')
    sucursal = texto_json(datos, 'nueva_sucursal')
    rutas = {
        "Cajero": "vista_cajero",
        "Bodega": "vista_bodeguero",
        "Admin": "vista_admin",
        "Gerente": "vista_gerente"
    }
    if 'nuevo_password' in datos:
        return jsonify(success=False, message='La contraseña la define el usuario en su primer acceso.'), 400
    if not 1 <= len(usuario) <= 80 or rol not in rutas or sucursal not in {'Central', 'Maipú', 'Puente Alto', 'La Florida'}:
        return jsonify(success=False, message='Ingresa un usuario, un rol y una sucursal válidos.'), 400

    db = ConexionBaseDatos().conexion
    with db:
        db.execute("BEGIN IMMEDIATE")
        if not verificar_clave_admin(db, texto_json(datos, 'admin_password')):
            return jsonify(success=False, message='La contraseña del administrador es incorrecta.'), 403
        cursor = db.execute("""
            INSERT INTO usuarios (usuario, rol, sucursal, ruta) VALUES (?, ?, ?, ?)
            ON CONFLICT(usuario) DO NOTHING
        """, (usuario, rol, sucursal, rutas[rol]))
        if cursor.rowcount == 0:
            return jsonify(success=False, message=f"El usuario '{usuario}' ya existe."), 409
        codigo = emitir_codigo_acceso(db, cursor.lastrowid)
        registrar_auditoria(cursor, f"Admin ({session['usuario']})", 'CREACION_USUARIO',
                            f"Nuevo perfil '{usuario}' ({rol}, {sucursal}). Código emitido para envío al correo personal registrado.")
    return sin_cache(jsonify(success=True, usuario=usuario, codigo=codigo)), 201

@app.route('/api/stock-consolidado', methods=['GET'])
def get_stock_consolidado():
    if 'rol' not in session:
        return jsonify(success=False, message='Sesión requerida.'), 401
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    cursor.execute("""
        SELECT sku, nombre, proveedor, lead_time_dias, precio, sucursal, stock, umbral, t_alt
        FROM inventario_sucursales
        ORDER BY sku, sucursal
    """)
    filas = [dict(row) for row in cursor.fetchall()]
    
    consolidado = {}
    hay_alerta = False
    detalles = []

    mes_actual = datetime.now().month

    for f in filas:
        sku = f['sku']
        t_alt = int(f.get('t_alt') or 0)
        en_temporada_alta = (t_alt != 0 and mes_actual == t_alt)
        nombre_temporada = NOMBRES_MESES.get(t_alt, "Estable todo el año")

        evaluador = EvaluadorUrgencia(
            EstrategiaTemporadaAlta(nombre_temporada) if en_temporada_alta else EstrategiaLeadTimeLargo()
        )
        umbral_efectivo, urgencia = evaluador.evaluar(f['lead_time_dias'], f['umbral'])

        if sku not in consolidado:
            consolidado[sku] = {
                "sku": sku,
                "nombre": f['nombre'],
                "proveedor": f['proveedor'],
                "lead_time": f['lead_time_dias'],
                "precio": f['precio'],
                "t_alt": t_alt,
                "nombre_temporada": nombre_temporada,
                "en_temporada_alta": en_temporada_alta,
                "stocks": {},
                "umbrales_sucursal": {},
                "umbrales_efectivos": {},
                "proveedores_sucursal": {},
                "precios_sucursal": {},
                "stock_total": 0
            }
        
        consolidado[sku]["stocks"][f['sucursal']] = f['stock']
        consolidado[sku]["umbrales_sucursal"][f['sucursal']] = f['umbral']
        consolidado[sku]["umbrales_efectivos"][f['sucursal']] = umbral_efectivo
        consolidado[sku]["proveedores_sucursal"][f['sucursal']] = f['proveedor']
        consolidado[sku]["precios_sucursal"][f['sucursal']] = f['precio']
        consolidado[sku]["stock_total"] += f['stock']
        
        if f['stock'] <= umbral_efectivo:
            hay_alerta = True
            detalles.append(
                f"SKU {sku} ({f['nombre']}) en {f['sucursal']}: {f['stock']} u. "
                f"[Nivel: {urgencia}]"
            )

    return jsonify({
        "mes_actual": mes_actual,
        "nombre_mes_actual": NOMBRES_MESES.get(mes_actual, ""),
        "productos": list(consolidado.values()),
        "alerta_activa": hay_alerta,
        "alertas": detalles,
        "detalles_alerta": " || ".join(detalles) if detalles else ""
    })

@app.route('/api/sku/temporada', methods=['POST'])
def actualizar_temporada_sku():
    if session.get('rol') != 'Cajero':
        return jsonify({"success": False, "message": "Modo Solo Lectura: Solo los vendedores (Cajero) pueden editar la temporada alta del SKU."}), 403

    datos = datos_json()
    sku = texto_json(datos, 'sku').upper()
    try:
        t_alt = int(datos.get('t_alt', -1))
    except (TypeError, ValueError):
        t_alt = -1

    if not sku or not 0 <= t_alt <= 12:
        return jsonify({"success": False, "message": "Indica un SKU válido y un valor de temporada entre 0 (Estable) y 12 (Diciembre)."}), 400

    db = ConexionBaseDatos().conexion
    with db:
        cursor = db.execute("UPDATE inventario_sucursales SET t_alt = ? WHERE sku = ?", (t_alt, sku))
        if cursor.rowcount == 0:
            return jsonify({"success": False, "message": f"SKU {sku} no encontrado en el catálogo."}), 404
        etiqueta = NOMBRES_MESES[t_alt]
        sucursal_actor = session.get('sucursal', 'Sucursal')
        registrar_auditoria(
            cursor,
            f"Cajero ({sucursal_actor})",
            "ACTUALIZACION_TEMPORADA_SKU",
            f"SKU {sku}: régimen estacional actualizado a t_alt={t_alt} ({etiqueta})."
        )
    return jsonify({
        "success": True,
        "sku": sku,
        "t_alt": t_alt,
        "nombre_temporada": etiqueta,
        "message": f"Temporada de {sku} actualizada a: {t_alt} ({etiqueta})."
    })

@app.route('/api/buscar-sku/<sku>', methods=['GET'])
def buscar_sku(sku):
    if 'rol' not in session:
        return jsonify(success=False, message='Sesión requerida.'), 401
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    cursor.execute("SELECT nombre, precio FROM inventario_sucursales WHERE sku = ? LIMIT 1", (sku.strip().upper(),))
    res = cursor.fetchone()
    if res:
        return jsonify({"encontrado": True, "nombre": res['nombre'], "precio_venta": res['precio']})
    return jsonify({"encontrado": False})

@app.route('/api/vender', methods=['POST'])
def vender():
    data = request.json
    sku = data.get('sku', '').strip().upper()
    sucursal = session.get('sucursal', data.get('sucursal', '')).strip()
    cant = int(data.get('cantidad', 1))
    rol_usuario = session.get('rol', '')
    
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Cajero':
        return jsonify({"success": False, "message": "Modo Solo Lectura: Solo el Cajero de sucursal puede vender."}), 403

    cursor.execute("SELECT stock, nombre FROM inventario_sucursales WHERE sku = ? AND sucursal = ?", (sku, sucursal))
    res = cursor.fetchone()
    
    if not res or res['stock'] < cant:
        registrar_auditoria(cursor, f"{rol_usuario} ({sucursal})", "VENTA_FALLIDA", f"Sin stock de {sku} en {sucursal}.")
        db.commit()
        return jsonify({"success": False, "message": f"Stock insuficiente en sucursal {sucursal}."}), 400

    nuevo_stock = res['stock'] - cant
    cursor.execute("UPDATE inventario_sucursales SET stock = ? WHERE sku = ? AND sucursal = ?", (nuevo_stock, sku, sucursal))
    registrar_auditoria(cursor, f"{rol_usuario} ({sucursal})", "VENTA_LOCAL", f"Venta exitosa de {cant} u. de {sku} ({res['nombre']}) en {sucursal}.")
    db.commit()
    return jsonify({"success": True, "message": f"Venta registrada: {cant} u. de {sku} en {sucursal}."})

@app.route('/api/merma', methods=['POST'])
def registrar_merma():
    data = request.json
    sku = data.get('sku', '').strip().upper()
    sucursal = session.get('sucursal', data.get('sucursal', '')).strip()
    cant = int(data.get('cantidad', 1))
    motivo = data.get('motivo', 'Daño durante traslado')
    rol_usuario = session.get('rol', '')

    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Bodega':
        return jsonify({"success": False, "message": "Modo Solo Lectura: Acción exclusiva del Bodeguero (RF-05)."}), 403

    cursor.execute("SELECT stock, nombre FROM inventario_sucursales WHERE sku = ? AND sucursal = ?", (sku, sucursal))
    res = cursor.fetchone()

    if not res or res['stock'] < cant:
        return jsonify({"success": False, "message": f"Cantidad supera stock disponible en {sucursal}."}), 400

    cursor.execute("UPDATE inventario_sucursales SET stock = stock - ? WHERE sku = ? AND sucursal = ?", (cant, sku, sucursal))
    registrar_auditoria(cursor, f"{rol_usuario} ({sucursal})", "AJUSTE_NEGATIVO_MERMA", f"Descuento de {cant} u. de {sku} en {sucursal} por: {motivo}.")
    db.commit()
    return jsonify({"success": True, "message": f"Ajuste negativo registrado. Se descontaron {cant} u. de {sku} en {sucursal}."})

@app.route('/api/devolucion', methods=['POST'])
def registrar_devolucion():
    data = request.json
    sku = data.get('sku', '').strip().upper()
    sucursal = session.get('sucursal', data.get('sucursal', '')).strip()
    cant = int(data.get('cantidad', 1))
    rol_usuario = session.get('rol', '')

    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Cajero':
        return jsonify({"success": False, "message": "Solo el Cajero puede procesar devoluciones."}), 403

    cursor.execute("SELECT stock FROM inventario_sucursales WHERE sku = ? AND sucursal = ?", (sku, sucursal))
    res = cursor.fetchone()

    if not res:
        return jsonify({"success": False, "message": "Producto no encontrado en esta sucursal."}), 404

    cursor.execute("UPDATE inventario_sucursales SET stock = stock + ? WHERE sku = ? AND sucursal = ?", (cant, sku, sucursal))
    registrar_auditoria(cursor, f"{rol_usuario} ({sucursal})", "DEVOLUCION_RECIBIDA", f"Devolución: +{cant} u. de {sku} en {sucursal}.")
    db.commit()
    return jsonify({"success": True, "message": f"Devolución procesada. Se sumaron {cant} u. al inventario de {sucursal}."})

@app.route('/api/pos-antiguo/homologar/<sku_antiguo>', methods=['GET'])
def homologar_pos_antiguo(sku_antiguo):
    if 'rol' not in session:
        return jsonify(success=False, message='Sesión requerida.'), 401
    tabla_homologacion = {
        "POS-CUA-OLD": "CUA-100",
        "POS-LIB-OLD": "LIB-BEST",
        "POS-PAC-OLD": "PAC-RES",
        "POS-FIL-OLD": "FILOS-490",
        "POS-LAP-OLD": "LAP-012",
        "POS-IMP-OLD": "IMP-300",
        "POS-MOCH-OLD": "MOCH-ESC",
        "POS-CALC-OLD": "CALC-570"
    }
    sku_nuevo = tabla_homologacion.get(sku_antiguo.strip().upper())
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if sku_nuevo:
        registrar_auditoria(cursor, "Sistema API POS", "HOMOLOGACION_SKU", f"Homologación POS: {sku_antiguo} ➔ {sku_nuevo}")
        db.commit()
        return jsonify({"success": True, "sku_antiguo": sku_antiguo, "sku_homologado": sku_nuevo})
    return jsonify({"success": False, "mensaje": "Código SKU no encontrado en POS Antiguo."}), 404

@app.route('/api/traspaso', methods=['POST'])
def solicitar_traspaso():
    data = request.json
    sku = data.get('sku', '').strip().upper()
    origen = session.get('sucursal', data.get('origen', '')).strip()
    destino = data.get('destino', '').strip()
    cant = int(data.get('cantidad', 1))
    rol_usuario = session.get('rol', '')
    
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Bodega':
        return jsonify({"success": False, "message": "Modo Solo Lectura: Acción exclusiva del Bodeguero."}), 403

    cursor.execute("SELECT stock, nombre FROM inventario_sucursales WHERE sku = ? AND sucursal = ? ORDER BY id ASC", (sku, origen))
    stock_origen = cursor.fetchone()
    
    if not stock_origen or stock_origen['stock'] < cant:
        return jsonify({"success": False, "message": f"Stock insuficiente en {origen} para el traspaso."}), 400

    cursor.execute("UPDATE inventario_sucursales SET stock = stock - ? WHERE sku = ? AND sucursal = ?", (cant, sku, origen))
    cursor.execute("UPDATE inventario_sucursales SET stock = stock + ? WHERE sku = ? AND sucursal = ?", (cant, sku, destino))
    
    registrar_auditoria(cursor, f"{rol_usuario} ({origen})", "TRASPASO_FIFO_EXITOSO", f"Traspaso FIFO de {cant} u. de {sku} desde {origen} hacia {destino}.")
    db.commit()
    return jsonify({"success": True, "message": f"Traspaso FIFO de {cant} u. de {sku} realizado de {origen} a {destino}."})

@app.route('/api/ordenes', methods=['GET', 'POST'])
def gestionar_ordenes():
    if 'rol' not in session:
        return jsonify(success=False, message='Sesión requerida.'), 401
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    
    if request.method == 'POST':
        data = request.json
        rol_usuario = session.get('rol', '')
        
        if rol_usuario != 'Bodega':
            return jsonify({"success": False, "message": "Solo el Bodeguero puede crear borradores de órdenes (RF-10)."}), 403

        sucursal = session.get('sucursal', data.get('sucursal', 'Maipú')).strip()
        proveedor = data.get('proveedor', '').strip()
        sku = data.get('sku', '').strip().upper()
        nombre_prod = data.get('nombre_producto', '').strip()
        cantidad = int(data.get('cantidad', 1))
        precio_unitario = float(data.get('precio_unitario', 0))

        if cantidad < 1 or precio_unitario <= 0:
            return jsonify({"success": False, "message": "Ingresa una cantidad y un costo unitario mayores a cero."}), 400

        cursor.execute("""
            INSERT INTO ordenes_compra (sucursal, proveedor, sku, nombre_producto, cantidad, precio_unitario, estado, fecha) 
            VALUES (?, ?, ?, ?, ?, ?, 'BORRADOR', datetime('now', 'localtime'))
        """, (sucursal, proveedor, sku, nombre_prod, cantidad, precio_unitario))
        
        orden_id = cursor.lastrowid
        registrar_auditoria(cursor, f"{rol_usuario} ({sucursal})", "ORDEN_CREADA_BORRADOR", f"Orden #{orden_id} en BORRADOR ({sku} x{cantidad} u.) para {sucursal}.")
        db.commit()
        return jsonify({"success": True, "message": f"Orden de Compra #{orden_id} enviada en estado BORRADOR al Administrador."})
    
    cursor.execute("SELECT * FROM ordenes_compra ORDER BY id DESC")
    return jsonify([dict(row) for row in cursor.fetchall()])

@app.route('/api/ordenes/aprobar/<int:orden_id>', methods=['POST'])
def aprobar_orden(orden_id):
    rol_usuario = session.get('rol', '')
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Admin':
        return jsonify({"success": False, "message": "Solo el Administrador General puede aprobar órdenes (RF-10)."}), 403

    cursor.execute("SELECT sucursal, sku, nombre_producto, cantidad, precio_unitario, proveedor, estado FROM ordenes_compra WHERE id = ? AND estado = 'BORRADOR'", (orden_id,))
    orden = cursor.fetchone()
    
    if not orden:
        return jsonify({"success": False, "message": "Orden no encontrada o ya fue aprobada."}), 404

    cursor.execute("UPDATE ordenes_compra SET estado = 'APROBADA - EN TRÁNSITO' WHERE id = ?", (orden_id,))
    detalles_log = f"Orden #{orden_id} APROBADA financieramente. En tránsito hacia {orden['sucursal']} (Stock pendiente)."
    registrar_auditoria(cursor, "Admin (Central)", "ORDEN_APROBADA_TRANSITO", detalles_log)
    db.commit()

    return jsonify({"success": True, "message": f"Orden #{orden_id} aprobada con éxito. Queda en estado 'EN TRÁNSITO' hasta su recepción física en bodega."})

@app.route('/api/ordenes/recibir/<int:orden_id>', methods=['POST'])
def recibir_orden(orden_id):
    rol_usuario = session.get('rol', '')
    sucursal_actual = session.get('sucursal', '')
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Bodega':
        return jsonify({"success": False, "message": "Solo el Bodeguero puede confirmar la recepción física."}), 403

    cursor.execute("SELECT sucursal, sku, nombre_producto, cantidad, precio_unitario, proveedor, estado FROM ordenes_compra WHERE id = ? AND estado = 'APROBADA - EN TRÁNSITO'", (orden_id,))
    orden = cursor.fetchone()
    
    if not orden:
        return jsonify({"success": False, "message": "Orden no encontrada o no está en tránsito."}), 404

    if orden['sucursal'].strip() != sucursal_actual:
        return jsonify({"success": False, "message": f"Esta orden pertenece a {orden['sucursal']}. No puedes recibirla desde {sucursal_actual}."}), 403

    suc = orden['sucursal'].strip()
    sku = orden['sku'].strip().upper()
    cant = int(orden['cantidad'])
    precio_costo = float(orden['precio_unitario'])
    proveedor_nuevo = orden['proveedor'].strip()
    nombre_nuevo = orden['nombre_producto'].strip() if orden['nombre_producto'] else f"Producto {sku}"

    cursor.execute("SELECT id, stock, precio FROM inventario_sucursales WHERE sku = ? AND sucursal = ?", (sku, suc))
    existente = cursor.fetchone()

    if existente:
        nuevo_stock = existente['stock'] + cant
        # Se conserva el precio de venta vigente del catálogo al recepcionar mercadería
        cursor.execute("""
            UPDATE inventario_sucursales 
            SET stock = ?, proveedor = ?, nombre = ?
            WHERE sku = ? AND sucursal = ?
        """, (nuevo_stock, proveedor_nuevo, nombre_nuevo, sku, suc))
    else:
        referencia_sku = cursor.execute(
            "SELECT precio, umbral, lead_time_dias, t_alt FROM inventario_sucursales WHERE sku = ? LIMIT 1",
            (sku,)
        ).fetchone()
        precio_inicial = referencia_sku['precio'] if referencia_sku else precio_costo
        umbral_inicial = referencia_sku['umbral'] if referencia_sku else 5
        lead_inicial = referencia_sku['lead_time_dias'] if referencia_sku else 5
        t_alt_inicial = referencia_sku['t_alt'] if referencia_sku else 0
        cursor.execute("""
            INSERT INTO inventario_sucursales (sku, nombre, proveedor, lead_time_dias, precio, sucursal, stock, umbral, t_alt)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (sku, nombre_nuevo, proveedor_nuevo, lead_inicial, precio_inicial, suc, cant, umbral_inicial, t_alt_inicial))

    cursor.execute("UPDATE ordenes_compra SET estado = 'RECIBIDA Y FINALIZADA' WHERE id = ?", (orden_id,))
    detalles_log = f"Recepción física de orden #{orden_id}. +{cant} u. de {sku} sumadas al inventario de {suc}."
    registrar_auditoria(cursor, f"Bodega ({suc})", "RECEPCION_FISICA_MERCADERIA", detalles_log)
    db.commit()

    return jsonify({"success": True, "message": f"Recepción física confirmada. Stock +{cant} u. sumado en inventario de {suc}."})

@app.route('/api/umbral/actualizar', methods=['POST'])
def actualizar_umbral():
    data = request.json
    sku = data.get('sku', '').strip().upper()
    sucursal = data.get('sucursal', '').strip()
    umbral = int(data.get('umbral', 5))
    rol_usuario = session.get('rol', '')

    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    if rol_usuario != 'Admin':
        return jsonify({"success": False, "message": "Acceso Denegado: Exclusivo Administrador General (RF-14)."}), 403
    if umbral < 0 or not sku or not sucursal:
        return jsonify({"success": False, "message": "Ingresa un SKU, sucursal y umbral válido (0 o mayor)."}), 400

    cursor.execute("UPDATE inventario_sucursales SET umbral = ? WHERE sku = ? AND sucursal = ?", (umbral, sku, sucursal))
    if cursor.rowcount == 0:
        return jsonify({"success": False, "message": f"No se encontró el SKU {sku} en {sucursal}."}), 404
    registrar_auditoria(cursor, "Admin (Central)", "ACTUALIZACION_UMBRAL", f"Nuevo umbral Observer para {sku} en {sucursal}: {umbral} u.")
    db.commit()
    return jsonify({"success": True, "message": f"Umbral crítico de {sku} en {sucursal} actualizado a {umbral} u."})

@app.route('/api/reservas', methods=['GET', 'POST'])
def gestionar_reservas():
    if 'rol' not in session:
        return jsonify(success=False, message='Sesión requerida.'), 401
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    
    if request.method == 'POST':
        data = datos_json()
        sku = texto_json(data, 'sku').upper()
        sucursal = texto_json(data, 'sucursal')
        cliente = texto_json(data, 'cliente')
        cant = int(data.get('cantidad', 1))
        rol_usuario = session.get('rol', '')
        sucursal_origen = session.get('sucursal', sucursal)
        
        if rol_usuario != 'Cajero':
            return jsonify({"success": False, "message": "Modo Solo Lectura: Solo el Cajero puede generar reservas (RF-02)."}), 403
        if sucursal not in {'Maipú', 'Puente Alto', 'La Florida'} or not sku or not cliente or cant < 1:
            return jsonify({"success": False, "message": "Completa SKU, sucursal destino válida, cliente y cantidad."}), 400

        cursor.execute("SELECT id FROM reservas WHERE sku = ? AND sucursal = ? AND cliente = ? AND estado = 'ACTIVA'", (sku, sucursal, cliente))
        if cursor.fetchone():
            return jsonify({"success": False, "message": "Ya existe una reserva activa para este SKU y cliente en esa sucursal."}), 400

        cursor.execute("SELECT stock FROM inventario_sucursales WHERE sku = ? AND sucursal = ?", (sku, sucursal))
        res = cursor.fetchone()
        if not res or res['stock'] < cant:
            return jsonify({"success": False, "message": f"Stock insuficiente en {sucursal} (disponible: {res['stock'] if res else 0} u.)."}), 400
        
        cursor.execute("UPDATE inventario_sucursales SET stock = stock - ? WHERE sku = ? AND sucursal = ?", (cant, sku, sucursal))
        fecha_exp = (datetime.now() + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("""
            INSERT INTO reservas (sku, sucursal, sucursal_origen, cliente, cantidad, estado, fecha_expiracion)
            VALUES (?, ?, ?, ?, ?, 'ACTIVA', ?)
        """, (sku, sucursal, sucursal_origen, cliente, cant, fecha_exp))
        
        tipo_res = "inter-sucursal" if sucursal != sucursal_origen else "local"
        registrar_auditoria(
            cursor,
            f"Cajero ({sucursal_origen})",
            "RESERVA_CREADA",
            f"Reserva {tipo_res} 24h de {cant} u. de {sku} para {cliente} en {sucursal} (origen: {sucursal_origen})."
        )
        db.commit()
        return jsonify({"success": True, "message": f"Reserva {tipo_res} generada por {cant} u. de {sku} en {sucursal} (Válida 24h)."})

    cursor.execute("SELECT * FROM reservas WHERE estado = 'ACTIVA' ORDER BY id ASC")
    return jsonify([dict(row) for row in cursor.fetchall()])

@app.route('/api/reservas/cancelar/<int:reserva_id>', methods=['POST'])
def cancelar_reserva(reserva_id):
    rol_usuario = session.get('rol', '')
    sucursal_actual = session.get('sucursal', '')
    if not rol_usuario:
        return jsonify({"success": False, "message": "Sesión requerida."}), 401
    if rol_usuario not in {'Bodega', 'Cajero'}:
        return jsonify({"success": False, "message": "Modo Solo Lectura: Solo Cajero o Bodega pueden cancelar reservas."}), 403
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()

    cursor.execute("SELECT sku, sucursal, sucursal_origen, cantidad FROM reservas WHERE id = ? AND estado = 'ACTIVA'", (reserva_id,))
    res = cursor.fetchone()
    
    if not res:
        return jsonify({"success": False, "message": "Reserva no encontrada o ya inactiva."}), 404

    sucursales_autorizadas = {res['sucursal'], res['sucursal_origen'] or res['sucursal']}
    if rol_usuario in ['Bodega', 'Cajero'] and sucursal_actual not in sucursales_autorizadas:
        return jsonify({"success": False, "message": f"Acceso Denegado: Esta reserva pertenece a {res['sucursal']} (origen {res['sucursal_origen'] or res['sucursal']}). No puedes modificarla desde {sucursal_actual}."}), 403

    cursor.execute("UPDATE reservas SET estado = 'CANCELADA' WHERE id = ?", (reserva_id,))
    cursor.execute("UPDATE inventario_sucursales SET stock = stock + ? WHERE sku = ? AND sucursal = ?", (res['cantidad'], res['sku'], res['sucursal']))
    registrar_auditoria(cursor, f"{rol_usuario} ({sucursal_actual})", "RESERVA_CANCELADA", f"Cancelación de reserva #{reserva_id} en {res['sucursal']}. Stock devuelto.")
    db.commit()
    return jsonify({"success": True, "message": f"Reserva #{reserva_id} cancelada y stock reintegrado en {res['sucursal']}."})

@app.route('/api/reservas/expirar', methods=['POST'])
def expirar_reservas():
    if session.get('rol') != 'Cajero':
        return jsonify({"success": False, "message": "Acción exclusiva del Cajero."}), 403
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute("SELECT id, sku, sucursal, cantidad FROM reservas WHERE estado = 'ACTIVA' AND fecha_expiracion <= ?", (ahora,))
    vencidas = cursor.fetchall()
    for r in vencidas:
        cursor.execute("UPDATE reservas SET estado = 'EXPIRADA' WHERE id = ?", (r['id'],))
        cursor.execute("UPDATE inventario_sucursales SET stock = stock + ? WHERE sku = ? AND sucursal = ?", (r['cantidad'], r['sku'], r['sucursal']))
        registrar_auditoria(cursor, "Sistema (Cron 24h)", "RESERVA_EXPIRADA_AUTO", f"Expiración automática reserva #{r['id']}.")
    db.commit()
    return jsonify({"success": True, "message": f"Se liberaron {len(vencidas)} reservas automáticamente al cumplir 24h."})

@app.route('/api/auditoria', methods=['GET'])
def get_auditoria():
    if session.get('rol') != 'Gerente':
        return jsonify([]), 403
    db = ConexionBaseDatos().conexion
    cursor = db.cursor()
    cursor.execute("SELECT * FROM bitacora_auditoria ORDER BY id DESC LIMIT 100")
    response = jsonify([dict(row) for row in cursor.fetchall()])
    response.headers['Cache-Control'] = 'no-store'
    return response

if __name__ == '__main__':
    app.run(debug=True, port=5000)
