# Piloto de admisión de lotes de YouTube

**Prototipo de revisión. No se importa desde el MCP, no publica y no cambia producción.**

- Presupuesto inicial: dos por canal en ventana de 24 horas. Un lote exacto puede contener dos Shorts públicos y publicarlos en secuencia el mismo día. Una ampliación a 4, 5 o 6 requiere capacidad configurada y revisada, y consentimiento para ese lote; no se activa por petición del conector.
- La aprobación desde la página necesita identificar al dueño, y vincular el comprobante verificable a archivos, metadatos, canal, visibilidad, horarios, versión y expiración. El emisor no puede publicar. El manifiesto no lo elige el llamante del publicador.
- Ambas rutas deben compartir una única transacción de admisión y el mismo registro. Si una subida está pendiente o incierta, no se envía la siguiente. Solo una lectura de YouTube puede reconciliar una subida incierta. Nunca repetir un envío solo por un timeout.
- El piloto que verificó la identidad real desde Android emitió un comprobante de prueba. No es una autorización de carga ni prueba de esta integración.

Prueba aislada: `cd experiments/youtube-batch-pilot && python3 -B -m unittest -q`. No se usan credenciales ni red.

Pendiente antes de volverlo invocable: unificar reserva y reconciliación con la ruta manual, migración y reversión del registro, fijar el emisor y consumidor en staging, revisión independiente y controles de despliegue. La firma manual sigue vigente.
