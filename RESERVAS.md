# Reservas y suscriptores (Google Sheets)

El portal guarda las reservas y los registros de clientes en la planilla
**Time for Events** de Google Sheets. No se usan tablas de SQLite para estos datos.

## Configuración

1. El archivo de credenciales debe estar en la raíz del proyecto:

   ```
   Time for Events/credentials_tfe.json
   ```

   También se puede indicar otra ruta con la variable de entorno
   `TFE_CREDENTIALS_FILE`.

2. La planilla debe estar compartida con el bot:

   ```
   bot-sheets@para-hojas-de-calculo.iam.gserviceaccount.com
   ```

   Con permiso de **Editor** (no alcanza con lector).

3. El ID de la planilla está en `tfe_sheets.py` (`SHEET_ID`). Se puede cambiar
   con la variable de entorno `TFE_SHEET_ID`.

## Pestañas

### Suscriptores

| Fecha de registro | Nombre | Apellido | DNI | WhatsApp | Horario de trabajo | Preferencial |
| --- | --- | --- | --- | --- | --- | --- |

- `Horario de trabajo`: `Mañana` o `Tarde`.
- `Preferencial`: `Sí` cuando el administrador marca al cliente con la
  estrellita en el panel; si no, `No`. El dato se conserva en la planilla.
- La fecha y hora de registro se guardan automáticamente.
- El DNI no se puede repetir.

### Reservas

| Fecha de solicitud | Nombre | Apellido | DNI | WhatsApp | Fecha de la reserva | Hora de la reserva | Cantidad de personas | Notas | Estado | Leída | Reservado por |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

- `Fecha de solicitud`: momento exacto en que el cliente envió la reserva.
- `Fecha de la reserva` / `Hora de la reserva`: lo que pidió el cliente.
- `Cantidad de personas`: entre 1 y 30.
- `Estado`: se guarda como `Pendiente`.
- `Leída`: `No` hasta que la reserva se marca como leída en la bandeja de
  notificaciones del sistema; allí pasa a `Sí`.
- `Reservado por`: nombre y apellido de la cuenta con la que se hizo la
  reserva. Si la reserva se hizo sin iniciar sesión, queda vacío.

La pestaña **Reservas** no repite el horario de trabajo del cliente: ese dato
pertenece al registro de **Suscriptores**. Así la reserva queda simple y
enfocada en lo que el equipo necesita para atender la mesa.

## Flujo del portal

1. El cliente se registra en **Mi cuenta** con nombre, apellido, DNI, WhatsApp y
   horario de trabajo. El registro se agrega a **Suscriptores**.
2. El cliente inicia sesión con **nombre + DNI**, o completa sus datos
   directamente en el modal de reserva.
3. Desde el modal de **Reserva** indica fecha, hora y cantidad de personas (las
   notas son opcionales). Se agrega a **Reservas** con la fecha y hora de la
   solicitud.
4. El equipo ve la reserva en la campana de notificaciones del sistema.
   Al abrirla o marcar todo como leído, se actualiza la columna `Leída`.
5. En **Mi cuenta**, el cliente logueado ve sus reservas próximas dentro del
   mismo modal. Solo se muestran las reservas futuras: las fechas y horarios
   que ya pasaron dejan de aparecer. Las reservas hechas como invitado no se
   asocian a ninguna cuenta.

## Panel administrativo: Reservas y Clientes

El menú lateral del administrador incluye **Reservas y Clientes**, con dos
solapas:

- **Reservas**: calendario mensual. Cada día muestra la cantidad de reservas y
  personas. Al hacer clic en un día se abre el detalle, donde se puede crear una
  reserva nueva, editarla, confirmarla, cancelarla o eliminarla. El buscador
  filtra por nombre, apellido, DNI, WhatsApp, fecha, hora, notas o estado, y al
  elegir un resultado abre directamente el día correspondiente.
- **Registrados**: un único buscador filtra los tres grupos a la vez:
  - **Trabajan de tarde** (izquierda).
  - **Clientes preferenciales** (centro).
  - **Trabajan de mañana** (derecha).
  Además, el ranking de **Habitúes** ordena a las personas por cantidad de
  reservas realizadas. La estrellita ★ de cada cliente lo marca o desmarca como
  preferencial; el cambio se guarda en la columna `Preferencial` de la pestaña
  **Suscriptores**. Los clientes preferenciales pasan al grupo central.

## Notas técnicas

- El frontend del sistema (bandeja de notificaciones) combina las reservas de la
  planilla con las notificaciones internas de reservas.
- Si Google Sheets no responde, el panel administrativo muestra los últimos
  datos guardados con un aviso, y la bandeja sigue funcionando con las
  notificaciones internas. Nunca se queda esperando indefinidamente.
- Las fechas y horas se guardan con la zona horaria de Argentina.
- Los encabezados heredados `Fecha del turno` y `Hora del turno` se renombran
  automáticamente a `Fecha de la reserva` y `Hora de la reserva` sin perder las
  filas existentes.

## Caché y estabilidad

- Las lecturas de la planilla se reutilizan 30 segundos. Pasado ese tiempo, la
  página responde al instante con lo último leído y actualiza la caché en
  segundo plano. Si hay dos pestañas o dos pedidos a la vez, se hace una sola
  consulta a Google y ambos comparten el resultado.
- Las conexiones a Google tienen timeout corto (4 s de conexión, 8 s de
  lectura) y un cortacircuitos: si falla dos veces seguidas, durante 30 segundos
  se responde al instante con lo cacheado en lugar de volver a esperar.
- Al arrancar el servidor se precalienta la caché en segundo plano para que la
  primera visita a **Reservas** no espere a la red.
- El botón **↻ Actualizar** de la página de Reservas fuerza una lectura nueva de
  Google (`/api/admin/reservas?refresh=1`). El resto del tiempo se usa la caché.
- El servidor usa **waitress** con keep-alive en lugar del servidor de
  desarrollo de Flask. Así no se abre una conexión nueva por cada pedido ni se
  agota el rango de puertos de Windows (que provocaba el mensaje "no conecta").
- La búsqueda de la agenda espera 350 ms desde la última tecla antes de
  consultar, y los sondeos de notificaciones tienen tiempo máximo, para que no
  se acumulen pedidos si el servidor está lento.

