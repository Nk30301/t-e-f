# ☕ Time for Events - Sistema de Gestión

Sistema completo de gestión para Time for Events con control de:
- 📊 Dashboard con métricas y gráficos
- 🪑 Gestión de mesas con layout visual (croquis)
- 📋 Sistema de pedidos por silla
- 👥 Control de empleados y asistencia (QR)
- 📦 Stock y proveedores
- 💰 Movimientos financieros
- 📅 Reservas de clientes
- 🔐 Gestión de usuarios con roles

## Instalación

```bash
pip install -r requirements.txt
```

## Ejecución

```bash
python app.py
```

La aplicación estará disponible en: `http://localhost:5000`

## Acceso

- **Administrador:** admin / admin123
- **Portal Clientes:** http://localhost:5000/portal

## Estructura

```
time-for-events/
├── app.py              # Aplicación principal
├── requirements.txt    # Dependencias
├── static/
│   └── css/
│       └── style.css   # Estilos
├── templates/          # Templates HTML
│   ├── base.html
│   ├── login.html
│   ├── dashboard.html
│   ├── negocio_ahora.html
│   ├── configuracion.html
│   ├── asistencia.html
│   ├── movimientos.html
│   └── clientes/
│       └── portal.html
└── uploads/            # Archivos subidos
```

## Funcionalidades

### Administrador
- Dashboard con gráficos de ingresos
- Control completo de mesas (crear, unir, layout visual)
- Gestión de menú por categorías
- Registro de empleados
- Sistema de asistencia con calendario
- Generación de PDFs de asistencia
- QR de entrada/salida
- Gestión de proveedores y stock
- Agenda de contactos

### Empleado
- Registro de entrada/salida con DNI
- Toma de pedidos por mesa y silla
- Vista de menú para tomar pedidos
- Descarga de reporte de asistencia

### Portal Clientes
- Menú/carta visible
- Ocupación en tiempo real
- Sistema de reservas
- Información del negocio

## Notas

- La primera vez que se ejecuta, se crea la base de datos con datos de ejemplo
- El QR de asistencia se puede imprimir y colocar en el establecimiento
- Los datos de las mesas se sincronizan entre configuración y "Negocio Ahora"
- El portal de clientes se puede acceder externamente con ngrok
