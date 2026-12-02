# Librerías Gomas Gómez

Aplicación web de demostración (prototipo local) para gestionar el inventario de una cadena de librerías con sucursales en Maipú, Puente Alto y La Florida. Incluye venta local, reservas inter-sucursales de 24 horas, configuración estacional por SKU (`t_alt`), abastecimiento en tres etapas, gestión de accesos, mesa de ayuda y auditoría gerencial.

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

Abre [http://localhost:5000](http://localhost:5000) e ingresa con una cuenta de demostración. El primer arranque crea `gomas_gomez.db` con 16 SKUs de catálogo, existencias por tienda, cuentas y operaciones de ejemplo. Los cambios se guardan en esa base entre reinicios.

### Configuración local

| Variable | Uso | Valor por defecto |
| --- | --- | --- |
| `GOMAS_DB_PATH` | Ruta a la base SQLite. Permite usar un archivo independiente para una demostración. | `gomas_gomez.db` en la carpeta del proyecto |
| `GOMAS_SECRET_KEY` | Clave de Flask para firmar las sesiones. Una clave local estable permite conservar sesiones entre reinicios. | Una clave aleatoria por proceso |

Para una demostración con datos nuevos, establece `GOMAS_DB_PATH` antes de arrancar. Por ejemplo, en PowerShell puedes usar `$env:GOMAS_DB_PATH = "gomas_demo.db"`. En macOS o Linux usa `export GOMAS_DB_PATH=gomas_demo.db`. Conserva las claves de sesión y las bases locales fuera del repositorio.

## Roles y cuentas de demostración

Estas cuentas se crean en una base nueva y usan la contraseña de demostración `1234`. El sistema identifica automáticamente el rol y la sucursal asociados al usuario al iniciar sesión.

| Rol | Usuarios de ejemplo | Funciones principales |
| --- | --- | --- |
| Cajero | `cajero_maipu`, `cajero_puente`, `cajero_florida` | Consultar inventario multi-sucursal, editar temporada alta por SKU (`t_alt`), registrar ventas y devoluciones, gestionar reservas locales o inter-sucursales y homologar SKU del POS antiguo. |
| Bodeguero | `bodega_maipu`, `bodega_puente`, `bodega_florida` | Registrar mermas y traspasos, consultar sugerencias de reposición (Strategy), crear borradores de compra con autocompletado y confirmar recepciones físicas. |
| Administrador General | `admin` | Crear perfiles, gestionar accesos y tickets, actualizar umbrales base y aprobar financieramente órdenes de compra. |
| Gerente | `gerente` | Consultar la bitácora y los indicadores globales. El panel permite abrir otras vistas en modo de consulta (`Split-Screen`). |

## Recorridos para la demostración

### Alta de usuario y primer acceso

1. Entra como administrador y abre **Gestión y creación de perfiles**.
2. Indica el usuario, rol y sucursal. Confirma el registro con tu contraseña de administrador.
3. El sistema emite un código único válido por 24 horas. Por **política corporativa de seguridad**, dicho código se envía al correo electrónico personal del empleado registrado en la empresa (en el entorno local de demostración se presenta por única vez en el recibo en pantalla).
4. En otra sesión, ingresa con el usuario nuevo y el código en el campo **Contraseña o código de acceso**.
5. Escribe la nueva contraseña dos veces. Cuando ambas entradas coincidan y cumplan la longitud de 8 a 128 caracteres, la aplicación abrirá el módulo correspondiente al usuario.

### Restablecimiento de contraseña

1. Desde el login, abre **¿Olvidé mi contraseña?** y envía una solicitud para una cuenta de demostración, por ejemplo `cajero_maipu`.
2. Entra como administrador y abre la tarjeta **Gestión de accesos y tickets**. La tarjeta muestra las solicitudes de contraseña pendientes y los tickets de soporte sin resolver.
3. En la solicitud, usa **Iniciar atención** para dejar constancia de la gestión. Después de verificar la identidad del trabajador, confirma con tu contraseña y usa **Resetear contraseña**.
4. Se emite un código de 24 horas para envío al correo personal registrado del empleado (mostrado en pantalla en el prototipo). La contraseña anterior y las sesiones previas quedan invalidadas (`version_clave`).
5. Si el código vence o se pierde, vuelve a **Cuentas pendientes de activación** y usa **Reemitir código**. La nueva emisión reemplaza a la anterior.

### Mesa de ayuda y seguimiento

1. Desde el login, abre **Soporte Técnico**, completa el nombre o usuario y describe el problema de acceso.
2. Envía el ticket y guarda el código hexadecimal de seguimiento de 24 caracteres. Puedes usarlo en **Consultar un ticket** desde la misma página.
3. En Administración, abre **Gestión de accesos y tickets**. Cambia el ticket de **Abierto** a **En atención** y luego a **Resuelto**.
4. Vuelve a consultar el ticket con su código para comprobar el estado.

### Inventario, estacionalidad (`t_alt`), sugerencias y compras

1. Entra como cajero. En el catálogo multi-sucursal, cada SKU dispone del selector **Temporada Alta (`t_alt`)**: `0` mantiene flujo de venta estable todo el año, mientras que los valores `1` a `12` indican el mes de temporada alta del producto. Cuando el mes calendario coincide con `t_alt`, el patrón Strategy aplica menor flexibilidad ante bajo stock (reforzando el umbral efectivo en un 50 %) y eleva la alerta a prioridad crítica.
2. En Caja, prueba una venta local, una devolución o una **reserva de 24 horas seleccionando cualquier sucursal con stock disponible** (local o inter-sucursal).
3. Entra como bodeguero. **Sugerencias de abastecimiento** muestra los SKU en o bajo su umbral efectivo y la urgencia calculada según `t_alt` y el plazo de reposición (*lead time*).
4. Crea un borrador desde el formulario de compras de Bodega (el nombre se autocompleta si el SKU ya existe en el catálogo).
5. Entra como administrador y aprueba financieramente el borrador. La orden pasa a **APROBADA - EN TRÁNSITO**.
6. Desde Bodega de la sucursal destinataria, confirma la recepción física: el inventario suma las unidades recibidas conservando el precio de venta vigente del catálogo.

### Bitácora gerencial

Inicia sesión como gerente y abre la bitácora. El panel lista los 100 eventos más recientes y se actualiza cada cinco segundos mientras permanece visible. Comprueba los registros de creación de usuario, solicitud, atención, restablecimiento, reemisión de código, activación, cambios de temporada `t_alt`, reservas inter-sucursales, compras y tickets.

## Estructura del proyecto

```text
gomasgomez/
├── app.py               # Rutas Flask, patrón Strategy, seguridad RBAC y esquema SQLite
├── requirements.txt     # Dependencias de Python
├── templates/           # Login, soporte, paneles operativos y pantallas de activación
└── README.md
```

| Ruta | Finalidad |
| --- | --- |
| `/` | Inicio de sesión automático por perfil y solicitud de cambio de contraseña |
| `/definir-password` | Definir la contraseña tras validar el código de un solo uso |
| `/soporte` | Crear o consultar un ticket de soporte |
| `/cajero`, `/bodeguero` | Operaciones de caja (ventas, reservas inter-sucursal, `t_alt`) y bodega |
| `/admin`, `/admin/accesos` | Administración y gestión de solicitudes |
| `/gerente` | Panel de gerencia y auditoría |
| `GET /api/stock-consolidado` | Existencias por SKU y sucursal, temporada `t_alt` y alertas Strategy |
| `POST /api/sku/temporada` | Edición manual de temporada alta (`t_alt` 0..12) por vendedores |
| `GET /api/auditoria` | Eventos recientes. Requiere una sesión de gerente |

La aplicación usa una conexión SQLite por solicitud (`flask.g`). Las contraseñas y los códigos de activación se guardan como hashes criptográficos. La bitácora conserva las acciones y sus referencias bajo permisos de aplicación.

## Alcance del prototipo actual

El repositorio implementa el nodo local funcional en Flask y SQLite sobre un único entorno prototipo; por ello, no incluye aún conexión activa con AWS Cloud ni sincronización inter-sucursales mediante PostgreSQL en la nube (prevista para la arquitectura objetivo de producción). Los códigos de activación se muestran en pantalla para facilitar las pruebas académicas en ausencia de un servidor de correo SMTP corporativo.
