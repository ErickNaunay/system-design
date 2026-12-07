# PSet 3 - ReservaU a escala

**Estudiante:** Valeria Alanuca - 00342425  
**Materia:** Diseño de Sistemas  
**Base:** PSet 1 y PSet 2, preservados en sus respectivas carpetas.

## 1. Estructura y ejecución

La carpeta requerida es **`psets/pset-03/implementacion/`**, **no** la raíz de `pset-03`. En el PSet 2 el profesor observó precisamente la ubicación del código/Dockerfile, por lo que en esta entrega se corrigió expresamente.

```text
psets/
  pset-01/                       (no se modifica)
  pset-02/                       (no se modifica)
  pset-03/
    README.md
    Requerimientos.pdf
    ModeloDominioYContextos.pdf
    CasosDeUsoYFlujos.pdf
    Arquitectura.pdf
    Hexagonal.pdf
    SecuenciaCancelar.pdf
    MaquinaEstadosOferta.pdf
    implementacion/
      dominio/
        __init__.py
        modelo.py
      casos_de_uso/
        __init__.py
        puertos.py
        servicios.py
      adaptadores/
        __init__.py
        api.py
        composicion.py
        infraestructura.py
        repositorios.py
      simulacion.py
      Dockerfile
      .dockerignore
```

Ejecutar desde `psets/pset-03/implementacion/`:

```bash
python3 simulacion.py
```

Con Docker, **desde ese mismo directorio**:

```bash
docker build -t reservau-v3 .
docker run reservau-v3
```

Se utiliza Python 3.12 y únicamente la biblioteca estándar: `sqlite3`, `threading`, `datetime`, `decimal`, etc. No se necesitan dependencias adicionales. HTTP, balanceo, reloj, SMS, correo, pasarela y cola son **simulados**. Los tres servidores existen como **tres instancias de adaptador API**, no como procesos HTTP reales, porque el enunciado no exige un servidor real. **Sharding y replicación se documentan, no se implementan.**

## 2. Conservación del PSet 2

Se mantienen: código Banner `00` + seis dígitos; franjas de Campus Norte (06:00-22:00) y Sur (07:00-23:00); canal por sede; prioridad de capitán estrictamente antes de las 18:00 con derivación de conflictos; cancelación de estudiante <2 h = NO_SHOW, capitán <24 h = NO_SHOW, anulación administrativa sin sanción; tres no-shows en un mes producen siete días de suspensión; estados terminales; recurrencias de 2-8 semanas todo o nada; bloqueos administrativos con clones independientes; `Reglas` singleton; Factory Method y Strategy; familias de sedes incompatibles con `EntornoSede`. El equipo prestado en recurrencias ahora se valida y reserva como recurso con calendario.

La antigua **`ReservaUFacade`** pasa a ser `ServicioReservas` dentro de la **capa de casos de uso**. Mantiene la orquestación, pero sus dependencias externas llegan por puertos inyectados. La simulación no invoca ese servicio para reservar o cancelar: crea solicitudes HTTP simuladas y llama a `Balanceador.enviar`.

## 3. Bounded contexts, agregados y value objects

| Contexto | Nombre del estudiante dentro del contexto | Agregado (raíz) | VO | Regla principal |
|---|---|---|---|---|
| Reservas | Solicitante, identificado por Banner | `CalendarioRecurso` | `Franja` (inmutable) | Sin solapamiento; máximo 2 reservas activas por estudiante, recurso y día |
| Reservas | Solicitante en la cola FIFO | `ListaEspera` lógica, `Oferta` | `Franja` | Una oferta activa 15 minutos; aceptación exclusiva |
| Reservas | Solicitante | `Solicitante` | Instantes de no-show | Tercero del mes activa suspensión 7 días |
| Pagos | Pagador externo: solamente `reserva_id` | `Garantia` | `Dinero` (inmutable) | Cobro único; devolución o retención |
| Notificaciones (infraestructura) | Destinatario | Mensaje pendiente/DLQ | ID de mensaje | 3 intentos y ack posterior al envío |

**¿Quién es dueño de la regla de 2 reservas?** `CalendarioRecurso`: mantiene los registros de un recurso y comprueba la cantidad antes de mutarse. No se garantiza en el caso de uso: una verificación fuera de la región crítica permitiría que dos solicitudes concurrentes pasaran el mismo chequeo.

**¿Por qué la garantía conoce `reserva_id` pero no `Reserva`?** Pagos es otro bounded context. Su agregado sólo necesita el identificador y el estado de cancelación recibido por mensaje; si importara `Reserva`, dependería de detalles internos de Reservas y permitiría modificaciones cruzadas.

Los agregados devuelven `ReservaVista` inmutable, no su diccionario `_reservas`. Los repositorios regresan copias reconstruidas; una operación rechazada no modifica el agregado persistido. `Franja` y `Dinero` son `dataclass(frozen=True)` con validación al crear.

**Composite:** `Espacio.buscar()` existe tanto en `GrupoEspacios` como en `RecursoEspacio`. El árbol puede insertar `Ala Este` entre piso y sala sin cambiar la búsqueda. La cancha completa referencia ambos calendarios (`mitad_a` y `mitad_b`) y sólo se confirma si ninguno tiene un solapamiento. Los cambios de múltiples calendarios se guardan bajo un lock compartido, en un solo lote en memoria o una transacción `BEGIN IMMEDIATE` en SQLite.

## 4. Cálculo de tráfico y capacidad

Datos del stakeholder 7:

- 12.000 estudiantes activos en la hora de inscripciones.
- 20 consultas de disponibilidad por persona: **240.000 lecturas/hora**.
- 1,5 reservas promedio por persona: **18.000 escrituras/hora**.
- Total: **258.000 solicitudes/hora**.
- El 10% de ese tráfico se concentra en 1 minuto: **25.800 solicitudes/minuto**.
- Tasa pico: **25.800 / 60 = 430 solicitudes/segundo** (400 lecturas/s y 30 reservas/s).
- Capacidad de una instancia: 500 solicitudes/s.
- Mínimo matemático para resistir la caída de una instancia: `ceil(430/500) + 1 = 2 instancias`.
- Se despliegan **3 instancias**, como exige el enunciado. Si una cae, quedan 2 × 500 = **1.000 solicitudes/s**, superiores a 430. En una plataforma real la sobrecarga y las ráfagas justificarían medir p95 y dimensionar margen adicional.

**Algoritmo de balanceo:** *round-robin con health checks*. Son instancias equivalentes y sin sesiones locales; distribuye peticiones simples sin conocer el usuario. Se descartó *sticky sessions*, que ataría un usuario a un servidor y complicaría el failover. Si el **balanceador único** falla, cae el acceso aunque los tres servidores estén sanos: se propone un par activo/pasivo (o servicio de balanceo administrado redundante) con supervisión y failover. El simulador tiene un balanceador, pero el diagrama de producción muestra su respaldo.

## 5. Almacenamiento, shards, réplicas y consultas

**Clave de partición propuesta:** `hash(sede_id, recurso_id) % N` para distribuir el historial por recurso manteniendo en el mismo shard todas las franjas de ese recurso. Existe alta cardinalidad de recursos y el hash reparte mejor que particionar sólo por sede; **alternativa descartada:** usar únicamente `sede_id`, que generaría dos shards muy desiguales y hotspots durante inscripciones. Las canchas populares podrían seguir siendo calientes, por lo que habría que monitorizar su carga y escalarlas individualmente.

| Consulta frecuente | Ruta con esta clave | Fuente de lectura | Razón |
|---|---|---|---|
| Disponibilidad de un recurso/fecha | **Un shard** por `(sede,recurso)` | Réplica para mostrar, con caducidad ≤30 s; **primaria** al confirmar | Respuesta UI tolera obsolescencia acotada; confirmar no |
| Mis reservas de un estudiante | **Scatter-gather** entre shards, salvo índice secundario/proyección por estudiante | Réplica; **primaria/read-your-writes** inmediatamente después de crear | El identificador del estudiante no es la clave de partición |
| Ocupación semanal por sede | **Scatter-gather** con filtro de sede y agregación | Réplicas o almacén analítico | Recorre múltiples recursos de esa sede; no bloquea escrituras |
| Verificación previa a una reserva | **Un shard** (o grupo coordinado si cancha completa) | **Siempre primaria** bajo transacción | Evita confirmar según réplicas atrasadas |

**Read-your-writes:** después de confirmar, el cliente recibe el ID y lee la reserva recién escrita en la primaria o mediante un token/posición de consistencia; la réplica sólo se utiliza cuando ha alcanzado esa posición. Un usuario nunca debe observar una confirmación propia como ausente por lag.

**Cuando se añadan dos sedes:** el par `(sede,recurso)` seguirá enroutando; se incorporan nuevas claves y, si el crecimiento supera la capacidad, se aumenta `N` con hashing consistente y migración controlada. No se concentra el historial de cinco años en el mismo shard por la sola sede. Sharding/replicación están **diseñados, no emulados por bases distribuidas**.

## 6. Caché y CDN

- **Cache-aside** para consultas de disponibilidad por `(nodo, fecha, hora_inicio, duracion_min)`, TTL **30 segundos** (RNF-18). En 50 consultas idénticas, 1 accede al repositorio y 49 son hits.
- **Observer** invalida entradas de esa fecha cuya franja se solape con cualquier reserva modificada, inclusive búsquedas de grupos/antecesores, para no esperar 30 segundos ante cambios que el proceso ya conoce.
- Una confirmación **no consulta la caché** para decidir: abre el agregado desde el repositorio autoritativo y valida dentro de una operación protegida.
- **CDN** distribuye fotos de espacios y mapas de edificios, archivos estáticos comunes; no sirve el estado dinámico de disponibilidad. Es diferente de la caché de consultas.

## 7. Observer frente a cola

| Evento | Medio | Si receptor falla / si corre en otro servidor |
|---|---|---|
| `CalendarioRecurso.ocupada` | Observer en proceso -> caché | Invalida la caché local inmediatamente después del commit; en producción distribuida requiere publicar invalidación/versión a todas las cachés |
| `CalendarioRecurso.liberada` | Observer en proceso -> lista de espera | Genera oferta FIFO sólo tras guardar; en producción la activación se haría mediante publicación durable y consumidor idempotente |
| Reserva confirmada / anulada | Cola de notificaciones | No afecta el HTTP 201/200; el trabajador reintenta y manda a DLQ tras tres fallos |
| Cancelación con garantía | Cola `PAGOS_RESULTADO` | Reservas sólo publica `{reserva_id, estado_reserva}`; Pagos actualiza su agregado de manera asíncrona e idempotente |
| Fallo de correo / SMS | Cola, trabajador y DLQ | Se conserva el mensaje hasta entrega o revisión manual; no se interpreta como fallo de la reserva |

En producción se utilizaría una **cola durable** y publicación transaccional (*outbox*) para no perder mensajes entre commit y publicación. La simulación muestra el comportamiento con una cola en memoria y reloj controlado: no promete durabilidad ante apagado del proceso.

## 8. Contrato REST versionado

Formato antiguo de `POST /v1/reservas`: `{"usuario":"00100012", "recurso":"cancha_2", "fecha":"2027-02-20", "hora":18}`. Formato nuevo: `{"usuario":"00100013", "recurso":"sala_b", "fecha":"2027-02-20", "inicio":"18:30", "duracion_min":90}`. **El cambio de hora entera a inicio + duración, necesario para salas de 30/90 minutos, exige /v2/**; ambos contratos usan la misma reserva interna. La vista `/v1/` devuelve la hora entera (sin precisión de minutos), limitación natural de la app antigua.

| Método | Ruta | Cuerpo / campos principales | Respuestas | ¿Idempotente? |
|---|---|---|---|---|
| GET | `/v1/disponibilidad/{nodo}` | `fecha`, `hora` (en solicitud simulada) | 200 lista, 404 | Sí |
| POST | `/v1/reservas` | `usuario`, `recurso`, `fecha`, `hora` | 201, 403, 409, 422 | No |
| GET | `/v1/reservas/{id}` | - | 200, 404 | Sí |
| GET | `/v1/mis-reservas/{banner}` | - | 200 | Sí |
| POST | `/v1/reservas/{id}/cancelar` | `usuario` | 200, 409, 422 | No (segunda transición se rechaza) |
| GET | `/v2/disponibilidad/{nodo}` | `fecha`, `inicio`, `duracion_min` | 200, 404, 422 | Sí |
| POST | `/v2/reservas` | `usuario`, `recurso`, `fecha`, `inicio`, `duracion_min`, `tipo`; cabecera `Idempotency-Key` | 201, 400, 403, 409, 422 | **Sí, por clave** |
| GET | `/v2/reservas/{id}` | - | 200, 404 | Sí |
| GET | `/v2/mis-reservas/{banner}` | - | 200 | Sí |
| POST | `/v2/reservas/{id}/cancelar` | `usuario` / `administrador` | 200, 409, 422 | No (segunda transición se rechaza) |
| POST | `/v2/espera` | `usuario`, `recurso`, `fecha`, `inicio`, `duracion_min` | 201, 422 | No (unirse dos veces es error) |
| POST | `/v2/ofertas/{id}/aceptar` | `usuario` | 201, 422 | No (oferta terminal) |
| POST | `/v2/pagos` | `reserva_id`, `monto`, cabecera `Idempotency-Key` | 201, 400, 422, 503 | **Sí, por clave** |
| POST | `/v2/recurrentes` | `usuario`, `recurso`, franja, `semanas`, `equipo_prestado`, `notas` | 201, 403, 409, 422 | No |
| POST | `/v2/bloqueos` | `administrador`, `motivo`, franja, `equipo_montaje`, `destinos` | 201, 422 | No |
| POST | `/v2/conflictos/{id}/resolver` | `administrador`, `favorece_capitan` | 200, 404 | No |

Rutas internas **sólo para impulsar la simulación**, no ofrecidas como contrato público: `POST /v2/_sim/procesar-cola`, `POST /v2/_sim/vencer-ofertas`.

**Idempotency-Key:** se guarda en `AlmacenIdempotencia` **compartido** entre las tres instancias, junto con un hash del cuerpo y la respuesta. Igual clave + cuerpo -> misma respuesta sin ejecutar la operación otra vez; igual clave + cuerpo distinto -> **HTTP 422**. La pasarela además usa esa clave para evitar cargos duplicados incluso si se pierde la respuesta después del cobro. En producción la tabla/almacén de claves requeriría persistencia y un índice único.

## 9. Tabla de decisiones de diseño

| Decisión | Requerimiento | Alternativa descartada | Qué se rompe sin ella | Clases y métodos |
|---|---|---|---|---|
| Hexagonal | RF-50, RNF-21 | Importar SQLite/HTTP en el dominio | Cambiar proveedor obliga a reescribir reglas | `PuertoRepositorioReservas`, `ServicioReservas`, `RepositorioMemoria`, `RepositorioSQLite` |
| Agregado Calendario | RF-33, RF-35, RNF-14 | Validar el máximo sólo en el controlador | Tres solicitudes concurrentes podrían confirmarse | `CalendarioRecurso.verificar/insertar/liberar` |
| Agregado ListaEspera/Oferta | RF-36..39 | Lista de usuarios sin estado de oferta | No hay vencimiento, exclusividad ni control de avisos | `ServicioReservas.unirse_espera/aceptar_oferta`, `Oferta` |
| Agregado Solicitante | RF-24..26 | Contar no-shows en la interfaz | Se salta suspensión cambiando cliente | `Solicitante.registrar_no_show/suspendido` |
| Agregado Garantia | RF-40..45 | Mantener el dinero en Reserva | Pagos queda acoplado y puede tener cargos duplicados | `Garantia.resultado`, `ContextoPagos.cobrar/al_resultado` |
| Composite | RF-31..33 | `if` por tipo de piso/edificio/recurso | Un ala nueva obliga a reescribir la búsqueda | `Espacio.buscar`, `GrupoEspacios`, `RecursoEspacio` |
| Observer | RF-37..39, RNF-18 | Revisar en bucle cada calendario | Caché y espera no reaccionan a liberar/ocupar | `CalendarioRecurso.suscribir/publicar`, `CacheDisponibilidad.al_evento` |
| Cache-aside | RNF-18, RNF-24 | Consultar repositorio 50 veces | Carga de lectura escala innecesariamente | `CacheDisponibilidad.consultar/al_evento` |
| Cola + trabajador + DLQ | RF-45, RF-46, RNF-16/22 | Enviar SMS síncrono durante HTTP | Caída del proveedor parece fracaso de reserva | `ColaMensajes.publicar/procesar_uno`, `AplicacionSimulada.trabajador` |
| Idempotencia | RF-44, RF-48, RNF-15 | Reprocesar cada reintento | Triple cargo y duplicación de reservas | `AlmacenIdempotencia.verificar/recordar`, `PasarelaSimulada.cobrar` |
| Versionado REST | RF-47, RNF-23 | Obligar a todos a actualizar | App antigua deja de funcionar | `APISinEstado._franja/_vista` |
| Balanceador + 3 API | RF-49, RNF-17/20 | Un servidor y sesiones locales | Caída a las 7:12 deja servicio fuera | `Balanceador.enviar`, `APISinEstado.health` |
| Clave de partición | Stakeholder 7: crecimiento 4 sedes y 5 años | Particionar sólo por sede | Hotspots y shards desequilibrados | Diseño `hash(sede_id,recurso_id)` (no implementado) |
| Réplicas | Stakeholder 7: consultas frecuentes | Todo en primaria | Lecturas compiten con reservas | Réplicas para lectura; primaria para confirmar (no implementado) |
| CDN | Stakeholder 7: foto y mapa | Mandar estáticos desde API | Consumo innecesario de ancho de banda | CDN en arquitectura (no implementado) |
| Factory / Strategy / Singleton (PSet 2) | RF-03, RF-22, RF-30 | Condicionales distribuidos | Prioridades, penalidades y config inconsistentes | `ReglaPrioridadEquipo`, `PoliticaEstudiante/Capitan`, `CreadorEstudiante/Equipo`, `Reglas` |
| Builder / Prototype (PSet 2) | RF-19..21, RF-27..29 | Constructores/copias manuales | Recurrencias parciales y plantillas compartidas | `ConstructorRecurrente`, `BloqueoPlantilla.clonar` |
| Abstract Factory (PSet 2) | RNF-08 | Crear validador y notificador por separado | Mezcla Norte / Sur | `FabricaNorte`, `FabricaSur`, `EntornoSede` |

## 10. Relación de los 11 escenarios con los requisitos

1. Buscar en cuatro niveles -> RF-31/32, Composite.
2. Media cancha, luego completa rechazada -> RF-33, `CalendarioRecurso`.
3. Tercera reserva en mismo recurso/día -> RF-35, RNF-14, agregado.
4. Dos personas en espera, vence la primera, acepta la segunda -> RF-36..39, Oferta/Observer.
5. Cincuenta lecturas, invalidación y consulta fresca -> RNF-18/19/24, caché.
6. Proveedor SMS Sur caído, recuperación y DLQ -> RF-46, RNF-16/22, cola.
7. Cobro con dos respuestas perdidas y cambio de monto con misma clave -> RF-40/44/48, RNF-15.
8. Reembolso de cancelación puntual y retención de NO_SHOW -> RF-42/43/45, cola a Pagos.
9. `/v1/` reserva a hora entera y `/v2/` sala de 90 minutos; lecturas cruzadas -> RF-47, RNF-23.
10. `api-1` cae después de cobro; `api-2` acepta reintento sin duplicarlo -> RF-49, RNF-20.
11. Tercera reserva en `RepositorioMemoria` y `RepositorioSQLite` -> RF-50, RNF-21.

**Validaciones adicionales:** concurrencia con tres hilos (máximo dos confirmaciones), recorridos PSet 2 (EntornoSede incompatible, prioridad/administrador, recurrentes todo o nada, bloqueo y tercer NO_SHOW mensual) y creación de VOs inválidos.

## 11. Alcance y limitaciones explícitas

- Lo que se ejecuta: simulación HTTP en memoria, 3 instancias API, lock compartido, SQLite real mediante stdlib, caché local con TTL, reintentos y DLQ en memoria, reloj controlado, pagos idempotentes simulados.
- Lo que se **propone**, pero **no se levanta**: balanceador HA externo, cluster de base de datos con shards/réplicas, cola durable con outbox, CDN, servidor HTTP real. Esto es coherente con que el enunciado no exige un servidor ni BD externos y permite simular red, pasarela y notificaciones.
- Los criterios seleccionados cuando el enunciado no daba número (p. ej. TTL de 30 segundos) se documentan como decisiones de diseño, no como citas atribuidas al stakeholder.