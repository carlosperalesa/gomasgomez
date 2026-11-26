# Librerías Gomas Gómez

Aplicación web de demostración para gestionar el inventario de una cadena de librerías con sucursales en Maipú, Puente Alto y La Florida. Incluye venta y reserva de productos, abastecimiento, gestión de accesos, soporte técnico y auditoría gerencial.

## Instalación y ejecución

Requisitos: Git, Python 3.10 o posterior y un navegador moderno. La aplicación usa Flask, SQLite, plantillas Jinja y JavaScript. Las plantillas cargan Tailwind CSS y, en algunas pantallas, Font Awesome desde CDN. La conexión a Internet permite cargar esos recursos visuales.

### Windows con PowerShell

```powershell
git clone https://github.com/carlosperalesa/gomasgomez.git
Set-Location gomasgomez
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app app run --port 5000
```

### macOS o Linux

```bash
git clone https://github.com/carlosperalesa/gomasgomez.git
cd gomasgomez
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m flask --app app run --port 5000
```

Abre [http://localhost:5000](http://localhost:5000) e ingresa con una cuenta de demostración. El primer arranque crea `gomas_gomez.db` con productos, existencias, cuentas y operaciones de ejemplo. Los cambios se guardan en esa base entre reinicios.

### Configuración local

| Variable | Uso | Valor por defecto |
| --- | --- | --- |
| `GOMAS_DB_PATH` | Ruta a la base SQLite. Permite usar un archivo independiente para una demostración. | `gomas_gomez.db` en la carpeta del proyecto |
| `GOMAS_SECRET_KEY` | Clave de Flask para firmar las sesiones. Una clave local estable permite conservar sesiones entre reinicios. | Una clave aleatoria por proceso |

Para una demostración con datos nuevos, establece `GOMAS_DB_PATH` antes de arrancar. Por ejemplo, en PowerShell puedes usar `$env:GOMAS_DB_PATH = "gomas_demo.db"`. En macOS o Linux usa `export GOMAS_DB_PATH=gomas_demo.db`. Conserva las claves de sesión y las bases locales fuera del repositorio.

## Roles y cuentas de demostración

Estas cuentas se crean en una base nueva y usan la contraseña de demostración `1234`. Selecciona el rol correspondiente en el inicio de sesión.

| Rol | Usuarios de ejemplo | Funciones principales |
| --- | --- | --- |
| Cajero | `cajero_maipu`, `cajero_puente`, `cajero_florida` | Consultar inventario por sucursal, registrar ventas y devoluciones, gestionar reservas y homologar SKU del POS antiguo. |
| Bodeguero | `bodega_maipu`, `bodega_puente`, `bodega_florida` | Registrar mermas y traspasos, consultar sugerencias de reposición, crear borradores de compra y confirmar recepciones. |
| Administrador General | `admin` | Crear perfiles, gestionar accesos y tickets, actualizar umbrales y aprobar órdenes de compra. |
| Gerente | `gerente` | Consultar la bitácora y los indicadores. El panel permite abrir otras vistas en modo de consulta. |

## Recorridos para la demostración

### Alta de usuario y primer acceso

1. Entra como administrador y abre **Gestión y creación de perfiles**.
2. Indica el usuario, rol y sucursal. Confirma el registro con tu contraseña de administrador.
3. Guarda el código que aparece en el recibo y entrégalo presencialmente. Es válido por 24 horas y se consume cuando el usuario guarda su contraseña.
4. En otra sesión, ingresa con el usuario nuevo, su rol y el código en el campo **Contraseña o código de acceso**.
5. Escribe la nueva contraseña dos veces. Cuando ambas entradas coincidan y cumplan la longitud de 8 a 128 caracteres, la aplicación abrirá el módulo del usuario.

### Restablecimiento de contraseña

1. Desde el login, abre **¿Olvidé mi contraseña?** y envía una solicitud para una cuenta de demostración, por ejemplo `cajero_maipu`.
2. Entra como administrador y abre la tarjeta **Gestión de accesos y tickets**. La tarjeta muestra las solicitudes de contraseña pendientes y los tickets de soporte sin resolver.
3. En la solicitud, usa **Iniciar atención** para dejar constancia de la gestión. Después de comprobar la identidad presencialmente, confirma con tu contraseña y usa **Resetear contraseña**.
4. Entrega el código que muestra el sistema. La contraseña anterior y las sesiones previas quedan invalidadas. El usuario emplea el código en el login y define su nueva contraseña dos veces.
5. Si el código vence o se pierde, vuelve a **Cuentas pendientes de activación** y usa **Reemitir código**. La nueva emisión reemplaza a la anterior.

### Mesa de ayuda y seguimiento

1. Desde el login, abre **Soporte Técnico**, completa el nombre o usuario y describe el problema de acceso.
2. Envía el ticket y guarda el código de seguimiento. Puedes usarlo en **Consultar un ticket** desde la misma página.
3. En Administración, abre **Gestión de accesos y tickets**. Cambia el ticket de **Abierto** a **En atención** y luego a **Resuelto**.
4. Vuelve a consultar el ticket con su código para comprobar el estado.

### Inventario, sugerencias y compras

1. Entra como bodeguero. **Sugerencias de abastecimiento** muestra los SKU en o bajo su umbral de stock y la urgencia calculada según el plazo de reposición o la temporada alta. Puedes plegar la sección o abrir **Abrir listado completo** para ver las mismas sugerencias en una vista ampliada.
2. Crea un borrador desde el formulario de compras de Bodega. Para un SKU conocido, el precio unitario de compra debe ser como máximo el 60 % del precio de venta.
3. Entra como administrador y aprueba el borrador. La orden pasa a **En tránsito**.
4. Desde Bodega, confirma la recepción física en la sucursal destinataria y comprueba la actualización del inventario.
5. En Caja, consulta el stock consolidado y prueba una venta, una devolución o una reserva de 24 horas con unidades disponibles.

### Bitácora gerencial

Inicia sesión como gerente y abre la bitácora. El panel lista los 100 eventos más recientes y se actualiza cada cinco segundos mientras permanece visible. Comprueba los registros de creación de usuario, solicitud, atención, restablecimiento, reemisión de código y activación, además de la creación y los cambios de estado de los tickets.

## Estructura del proyecto

```text
gomasgomez/
├── app.py               # Rutas Flask, reglas de negocio y esquema SQLite
├── requirements.txt     # Dependencias de Python
├── templates/           # Login, soporte, paneles y pantallas de activación
└── README.md
```

| Ruta | Finalidad |
| --- | --- |
| `/` | Inicio de sesión y solicitud de cambio de contraseña |
| `/definir-password` | Definir la contraseña tras validar el código presencial |
| `/soporte` | Crear o consultar un ticket de soporte |
| `/cajero`, `/bodeguero` | Operaciones de caja y bodega |
| `/admin`, `/admin/accesos` | Administración y gestión de solicitudes |
| `/gerente` | Panel de gerencia y auditoría |
| `GET /api/stock-consolidado` | Existencias por SKU y sucursal, y alertas de abastecimiento |
| `GET /api/auditoria` | Eventos recientes. Requiere una sesión de gerente |

La aplicación usa una conexión SQLite por solicitud. Las contraseñas y los códigos de activación se guardan como hashes. La bitácora conserva las acciones y sus referencias bajo permisos de aplicación.

## Alcance de la demostración

El repositorio publica el código fuente para ejecutar el proyecto localmente. La aplicación usa datos y credenciales de demostración, entrega presencial de códigos y almacenamiento SQLite local. La bitácora es un registro operativo del prototipo. El proyecto está pensado para pruebas y presentaciones académicas.
