# ReservaU a escala — PSet 3

Extensión arquitectónica y de escalabilidad de ReservaU sobre la base del PSet 2, incorporando los requerimientos de **Biblioteca y Servicios Estudiantiles** (5.º stakeholder), **Dirección Financiera** (6.º stakeholder) y **Dirección de Tecnología** (7.º stakeholder).

---

## 1. ¿Qué le pasó a la `ReservaUFacade` del PSet 2?

En el PSet 2 (`psets/pset-02/implementacion/facade.py`), `ReservaUFacade` concentraba cuatro responsabilidades acopladas en un único objeto con estado en memoria (`self._canchas`, `self._reservas`, `self._registro_lock`):

1. Punto de entrada único para el cliente (`simulacion.py`).
2. Orquestación de las reglas de reserva, recurrencia, cancelación y bloqueos.
3. Almacenamiento en memoria del catálogo y de las reservas.
4. Invocación síncrona del notificador por sede dentro de la misma operación.

Ese diseño no escala ni tolera fallos en el PSet 3: si se levantan 3 instancias detrás de un balanceador, cada `ReservaUFacade` tendría diccionarios aislados en `self`; si cae el proveedor de SMS de Campus Sur, la llamada síncrona aborta la confirmación; y migrar a SQLite obligaría a reescribir la clase entera.

Por ello, en el PSet 3 **`ReservaUFacade` desaparece como clase monolítica** y sus responsabilidades se separan en arquitectura hexagonal:

* **Punto de entrada:** pasa al adaptador `InstanciaAPI` (`/v1/` y `/v2/`, 100% sin estado en `self`) detrás de `BalanceadorRoundRobin` (`implementacion/adaptadores/http_y_balanceador.py`).
* **Orquestación:** se divide en casos de uso cohesivos y desacoplados (`BuscarEspaciosDisponibles`, `ReservarEspacioCasoUso`, `CancelarReservaCasoUso`, `UnirseListaEsperaCasoUso`, `AceptarOfertaEsperaCasoUso`, `ConsultarReservaCasoUso`, `CobrarGarantiaCasoUso` y `LiquidarGarantiaPorEventoCasoUso`) en `implementacion/casos_de_uso/servicios.py`.
* **Almacenamiento compartido:** sale de la aplicación hacia el puerto `RepositorioReservas` con dos adaptadores intercambiables (`RepositorioReservasEnMemoria` y `RepositorioReservasSQLite`) más `RepositorioGarantiasCompartido` y `AlmacenIdempotenciaCompartido`.
* **Notificaciones e integración con Pagos:** pasan a ser asíncronas mediante `ColaDeMensajes`, `TrabajadorNotificaciones` (con ACK post-envío y DLQ tras 3 intentos) y `TrabajadorPagos`.

---

## 2. Decisiones de escalabilidad

### 2.1 Estimación de tráfico y dimensionamiento de servidores

Datos del día de inscripciones (7:00 a 8:00):

* Estudiantes totales: $30{,}000$; estudiantes activos en la hora pico: $12{,}000$.
* Tráfico por estudiante activo: $20$ consultas de disponibilidad + $1.5$ reservas = $21.5$ solicitudes/hora.
* Solicitudes totales en la hora pico:
  $$12{,}000 \times 21.5 = 258{,}000 \text{ solicitudes/hora} \quad (240{,}000 \text{ lecturas} + 18{,}000 \text{ escrituras; razón } 13.3:1)$$
* Tráfico durante el **minuto pico** ($10\%$ de la hora):
  $$258{,}000 \times 0.10 = 25{,}800 \text{ solicitudes/minuto} = \frac{25{,}800}{60} = \mathbf{430 \text{ solicitudes/segundo (RPS)}}$$
  desglosadas en **$400$ lecturas/s** y **$30$ escrituras/s**.
* Capacidad máxima por servidor de aplicación: $500\text{ RPS}$.

**Servidores necesarios tolerando la caída de 1 servidor ($N - 1$):**

$$(N - 1) \times 500 \ge 430 \implies N - 1 \ge 0.86 \implies N_{\text{mín}} = 2$$

* Con $N = 1$ (el año pasado), la caída a las 7:12 deja $0\text{ RPS}$ (40 minutos fuera de servicio).
* Con $N = 2$, si uno cae el sobreviviente opera al $86\%$ ($430/500\text{ RPS}$), sin holgura ante micro-ráfagas, *garbage collection* o mantenimientos.
* Con **$N = 3$ instancias stateless** (implementadas en `BalanceadorRoundRobin`), la capacidad nominal es $1{,}500\text{ RPS}$; ante la caída de 1 instancia quedan 2 activas con **$1{,}000\text{ RPS}$** (carga del **$43\%$**), absorbiendo el pico y cualquier micro-ráfaga con 0 minutos de interrupción (`RNF-13`).

### 2.2 Balanceo de carga

* **Algoritmo elegido:** **Round-Robin** con *health checks* activos sobre `GET /health` (`BalanceadorRoundRobin`). Todas las instancias son idénticas y 100% *stateless*, y el tiempo de procesamiento de las operaciones HTTP (lectura en caché/BD o escritura + encolado) es uniforme. *(Alternativa descartada: Sticky Sessions por IP/cookie, que desequilibra tráfico detrás del NAT del campus y obliga a mantener estado por nodo).*
* **¿Qué pasa si se cae el balanceador y cómo evitar que sea SPOF?** Si existiera un solo balanceador, su caída volvería inaccesibles todas las instancias API aunque estuvieran sanas. En producción se despliega un **par Activo-Pasivo con IP flotante mediante VRRP/keepalived** (o un **Application Load Balancer gestionado multi-AZ** con múltiples nodos y *health checks* automáticos), eliminando al balanceador como punto único de falla.

### 2.3 Clave de partición (Sharding de la tabla de reservas)

* **Clave elegida:** **Hash de `recurso_id`**. *(Alternativa descartada: particionar por `sede_id`, que concentra el tráfico en la sede más grande generando hotspots y obliga a crear particiones desbalanceadas al sumar sedes).*
* **Criterio 1 — Reparto parejo de datos:** el hash distribuye uniformemente las canchas, salas, proyectores y equipos a lo largo de los 5 años de historial entre todos los shards, evitando que un edificio o campus sature un único nodo.
* **Criterio 2 — Impacto sobre las tres consultas frecuentes (de mayor a menor frecuencia):**
  1. **Disponibilidad de un recurso en una fecha** *(la más frecuente: 20 por estudiante, 400 lecturas/s en pico)* y la verificación/escritura del agregado `CalendarioRecurso` → **dirigidas a 1 solo shard**.
  2. **"Mis reservas" de un estudiante** → queda en **scatter-gather** entre shards (mitigable en producción con un índice secundario global o proyección por `solicitante_id`).
  3. **Reporte semanal de ocupación por sede** *(consulta analítica de baja frecuencia)* → queda en **scatter-gather**, ejecutada exclusivamente sobre una **réplica de lectura** para no afectar la operación interactiva.
* **¿Qué ocurre al sumar las 2 sedes nuevas el próximo año?** Usando *consistent hashing* sobre `recurso_id`, los nuevos recursos se reparten automáticamente entre los shards disponibles sin crear un *hotspot* por sede; si se agregan shards físicos adicionales, solo se migra una fracción acotada ($\approx 1/K$) de las llaves.

### 2.4 Réplicas de lectura y garantía *read-your-writes*

| Consulta / Operación | Destino | Justificación |
|---|---|---|
| **Verificación previa y confirmación de reserva (`CU1`)** | **Primaria** | Debe decidir siempre sobre el dato autoritativo más reciente (`RNF-15`); leer una réplica con retraso o la caché permitiría dobles reservas o superar las 2 reservas/día. |
| **1. Disponibilidad de un recurso en una fecha (`CU7`)** | **Caché → Réplica (en *cache miss*)** | Es el 93% del tráfico ($400\text{ lecturas/s}$). Tolera desfase acotado (`RNF-14`), descargando la primaria. |
| **2. "Mis reservas" de un estudiante** | **Primaria tras escribir (*read-your-writes*) / Réplica el resto del tiempo** | Evita que el estudiante deje de ver su reserva recién confirmada por lag de replicación. |
| **3. Reporte semanal de ocupación por sede** | **Réplica de lectura** | Consulta pesada de agregación sobre 5 años de historial; aislarla en réplica protege la latencia de reservas. |

**¿Cómo se garantiza que un estudiante vea su propia reserva justo después de hacerla?** Aplicando **read-your-writes**: al confirmar o cancelar una reserva, la API devuelve/registra la marca de tiempo o versión (`LSN`) de la última escritura del estudiante (o una ventana corta de afinidad de lectura, p. ej. 5–10 s). Durante esa ventana (o mientras la réplica no alcance ese `LSN`), la consulta "mis reservas" de ese estudiante se dirige a la **primaria**; fuera de ella, lee de una **réplica**.

### 2.5 Caché y CDN

* **Qué se cachea, estrategia y TTL:** se cachean las respuestas de disponibilidad por clave `(nodo_id, fecha, inicio, fin)` usando **Cache-aside** (`CacheDisponibilidad`) con **TTL = 60 segundos** y **invalidación inmediata por evento Observer** (`ocupada` / `liberada`).
* **¿Por qué invalidar además de usar TTL?** La invalidación por evento reduce a **0 segundos** el desfase frente a reservas, cancelaciones, aceptaciones o bloqueos procesados por ReservaU (`RNF-14`), mientras que el TTL de 60 s actúa como red de seguridad ante cambios externos, fallos de red o pérdida de un evento de invalidación. La decisión de confirmar una reserva **nunca** consulta la caché (`RNF-15`).
* **¿Qué sirve el CDN y por qué no la caché de aplicación?** El CDN sirve las **fotos de cada espacio y los mapas de los edificios**. Son activos estáticos, pesados (imágenes) e idénticos para los 30,000 estudiantes: servirlos desde el borde del CDN evita consumir memoria RAM de Redis (reservada para respuestas JSON dinámicas pequeñas y claves de idempotencia) y libera el ancho de banda y conexiones de los servidores de aplicación durante el pico de inscripciones.

### 2.6 Observer dentro del proceso vs. Cola de mensajes

| Evento del sistema | Mecanismo | Justificación (qué pasa si falla el receptor o corre en otro servidor) |
|---|---|---|
| `ocupada` / `liberada` → **Invalidar `CacheDisponibilidad`** | **Observer en proceso** *(en producción multi-instancia: invalidación sobre Redis compartido o Pub/Sub)* | La caché es descartable (tiene TTL de 60 s de respaldo) y solo necesita ejecutarse tras confirmar en el agregado; si la caché fallara, el sistema degrada a leer el repositorio sin corromper reservas. |
| `ocupada` / `liberada` → **Actualizar `ListaDeEspera` (crear/cerrar `OfertaEspera`)** | **Observer en proceso** *(misma unidad transaccional del contexto Reservas; el aviso al usuario sale luego por cola)* | Pertenece al mismo Bounded Context (`Reservas`) y requiere coherencia inmediata para cerrar ofertas activas antes de que otro acepte; el envío del mensaje al estudiante sí se desacopla vía cola. |
| **Confirmación, cancelación, anulación, oferta de espera o vencimiento → Notificar al estudiante (Correo Norte / SMS Sur)** | **Cola de mensajes durable + DLQ** (`ColaDeMensajes` + `TrabajadorNotificaciones`) | Depende de proveedores externos lentos o caídos (incidente SMS Campus Sur, `RNF-11`). Con Observer en proceso, una caída del proveedor abortaría la reserva o perdería el aviso si cae la instancia API. Con cola, la reserva responde `201`/`200` de inmediato, el trabajador reintenta hasta 3 veces con ACK post-envío desde cualquier servidor y mueve a DLQ si agota intentos. |
| **Resultado de cancelación (`cancelada_a_tiempo`, `anulada`, `no_show`) → Reembolso o retención de `Garantia`** | **Cola de mensajes durable** (`cola-eventos-pagos` + `TrabajadorPagos`) | Cruza la frontera entre dos Bounded Contexts (`Reservas` → `Pagos`) que operan en servidores/bases independientes. Si `Pagos` o la pasarela están caídos, la cola garantiza entrega eventual sin acoplar ni bloquear la cancelación y sin que `Reservas` escriba jamás en `Garantia`. |

---

## 3. Contrato REST (`/v1/` y `/v2/`)

### ¿Qué cambio entre versiones obligó a crear `/v2/`?

La app móvil original (`/v1/`) enviaba y recibía el horario como un único entero (`"hora": 18`), asumiendo implícitamente bloques fijos de 60 minutos que inician en punto (`:00`). Con el ingreso de Biblioteca (5.º stakeholder), las salas de estudio requieren inicios a la media hora (`:30`) y duraciones variables de `30`, `60` o `90` minutos (`"inicio": "18:30", "duracion_min": 90`). Cambiar el tipo y estructura del campo `hora` sobre `/v1/` habría roto el contrato JSON para el **50% de los estudiantes que no actualizarán la app este semestre**. Crear `/v2/` permite introducir el nuevo formato temporal, `Idempotency-Key`, pagos de garantía y lista de espera mientras `/v1/` sigue operando sobre el mismo repositorio traduciendo las reservas a su formato legado (`RF-34`).

### Tabla de endpoints

| Método | Ruta | Cuerpo / Parámetros | Respuestas posibles (código) | Idempotente |
|---|---|---|---|---|
| `GET` | `/health` | — | `200 OK`, `503 Service Unavailable` | **Sí** |
| `GET` | `/v1/disponibilidad` | Query: `nodo`, `fecha`, `hora` (`int`) | `200 OK`, `400 Bad Request`, `404 Not Found` | **Sí** |
| `POST` | `/v1/reservas` | `{"solicitante", "recurso", "fecha", "hora", "id_garantia"?, "cobrar_automatico"?}` | `201 Created`, `400`, `402`, `404`, `409` | **No** |
| `GET` | `/v1/reservas/{id}` | — | `200 OK` (`"hora": int`, `"horas_equivalentes"`), `404 Not Found` | **Sí** |
| `DELETE` | `/v1/reservas/{id}` | `{"actor", "motivo"?}` | `200 OK`, `400`, `403`, `404`, `409` | **No** *(1.ª cambia estado; 2.ª responde `409` por estado definitivo)* |
| `GET` | `/v2/disponibilidad` | Query: `nodo`, `fecha`, `inicio` (`"HH:MM"`), `duracion_min` (`int`) | `200 OK`, `400 Bad Request`, `404 Not Found` | **Sí** |
| `POST` | `/v2/pagos` | Header `Idempotency-Key` (obligatoria) + `{"titular", "id_reserva", "monto_centavos", "moneda"?}` | `201 Created`, `400`, `422` *(misma clave con otro cuerpo)* | **Sí** *(con `Idempotency-Key` en almacén compartido)* |
| `POST` | `/v2/reservas` | Header `Idempotency-Key` (opcional) + `{"solicitante", "recurso", "fecha", "inicio", "duracion_min", "id_garantia"?, "cobrar_automatico"?, "notas"?}` | `201 Created`, `400`, `402`, `404`, `409`, `422` *(misma clave con otro cuerpo)* | **Sí** *(cuando se envía `Idempotency-Key`)* |
| `GET` | `/v2/reservas/{id}` | — | `200 OK` (`"inicio": "HH:MM"`, `"duracion_min": int`), `404 Not Found` | **Sí** |
| `DELETE` | `/v2/reservas/{id}` | `{"actor", "motivo"?}` | `200 OK`, `400`, `403`, `404`, `409` | **No** *(2.ª llamada devuelve `409` sin re-procesar)* |
| `POST` | `/v2/lista-espera` | `{"solicitante", "recurso", "fecha", "inicio", "duracion_min"}` | `201 Created`, `400`, `404`, `409` | **No** *(2.ª llamada devuelve `409` por duplicado)* |
| `POST` | `/v2/lista-espera/aceptar` | `{"solicitante", "recurso", "fecha", "inicio", "duracion_min"}` | `201 Created`, `400`, `402`, `404`, `409`, `410 Gone` *(oferta vencida)* | **No** |
| `POST` | `/v2/lista-espera/vencimientos` | — *(dispara revisión de vencimientos de 15 min)* | `200 OK` (`{"ofertas_vencidas": [...]}`) | **Sí** *(una oferta vencida no vuelve a vencer)* |

---

## 4. Tabla maestra de decisiones

| Decisión | Requerimiento que la justifica | Alternativa que descartaste | Qué se rompe sin ella | Clases y métodos |
|---|---|---|---|---|
| **Arquitectura Hexagonal (Puertos y Adaptadores)** | `RF-22`, `RF-33`, `RNF-02`, `RNF-07` | Capas tradicionales acopladas directamente a SQLite y al SDK de SMS dentro de los servicios. | Migrar de memoria a SQLite o cambiar el proveedor de SMS obligaría a tocar las reglas de negocio y rompería pruebas deterministas del reloj. | `casos_de_uso/puertos.py` (`RepositorioReservas`, `RepositorioGarantias`, `Reloj`, `Notificador`, `PasarelaPagos`, `ColaPublicacion`, `CacheDisponibilidadPuerto`); `adaptadores/repositorios.py` (`RepositorioReservasEnMemoria`, `RepositorioReservasSQLite`); `adaptadores/servicios_externos.py` |
| **Agregado `CalendarioRecurso`** | `RF-02`, `RF-29`, `RNF-01`, `RNF-05`, `RNF-12` | Validar el tope de 2 reservas/día y los solapamientos con consultas sueltas desde el caso de uso. | Condición de carrera *check-then-act*: dos peticiones simultáneas desde dos teléfonos superan el límite de 2 reservas/día (incidente del primer lunes) o confirman reservas solapadas. | `dominio/reservas.py`: `CalendarioRecurso.validar_disponibilidad_y_tope()`, `.reservar()`, `.registrar_serie()`, `.cancelar_reserva()`, `.aplicar_bloqueo()`, `.reservas_activas()` |
| **Agregado `ListaDeEspera` (`OfertaEspera`)** | `RF-30`, `RF-31`, `RNF-01`, `RNF-09` | Consultar manualmente quién sigue en fila o cerrar la oferta solo al recibir el evento `ocupada`. | Duplicados en la fila FIFO, ofertas simultáneas para la misma franja o envío del falso aviso *"ya no está disponible"* a quien aceptó su propia oferta. | `dominio/lista_espera.py`: `ListaDeEspera.unirse()`, `.al_liberarse()`, `.al_ocuparse()`, `.revisar_vencimientos()`, `.consumir_oferta_para_aceptar()`; `OfertaEspera.aceptar()`, `.vencer()`, `.cerrar_por_ocupacion()` |
| **Agregado `Solicitante` (`Estudiante` / `Capitan`)** | `RF-03`, `RF-09`, `RF-17`, `RF-18`, `RF-32` | Condicionales `isinstance(solicitante, Capitan)` dispersos y conteo de no-shows fuera de la entidad. | Reglas duplicadas de prioridad/garantía/cancelación, no-shows duplicados por reserva o suspensiones inconsistentes. | `dominio/reservas.py`: `Estudiante.requiere_garantia_en()`, `.crear_reserva()`, `.registrar_no_show()`, `.esta_suspendido()`; `Capitan` (polimorfismo sin `if`) |
| **Agregado `Garantia` (Contexto Pagos)** | `RF-32`, `RF-33`, `RNF-01` | Guardar la referencia directa al objeto `Reserva` dentro de `Garantia` y modificarla desde `CancelarReservaCasoUso`. | Acoplamiento entre Bounded Contexts (violando la autonomía contable de Dirección Financiera) y posibilidad de reembolsar/retener dos veces la misma garantía. | `dominio/pagos.py`: `Garantia.reembolsar()`, `.retener()`, `.resumen_inmutable()`; `casos_de_uso/servicios.py`: `CobrarGarantiaCasoUso`, `LiquidarGarantiaPorEventoCasoUso` |
| **Value Objects inmutables (`FranjaHoraria`, `Dinero`)** | `RF-28`, `RF-32`, `RNF-01` | `Intervalo` mutable con validación manual y montos `float` en dólares. | Franjas inválidas (`inicio >= fin` o duración ilegal) circulando por el sistema, mutación accidental tras validar y errores de redondeo en dinero. | `dominio/valores.py`: `FranjaHoraria` (`desde_texto()`, `desde_hora_entera()`, `solapa()`), `Dinero` (`sumar()`, `restar()`, `texto()`), `ReglaBloqueHorario`, `ReglaSede` |
| **Composite + Cancha divisible** | `RF-01`, `RF-16`, `RF-26`, `RF-27` | Consultas separadas por nivel (`buscar_en_campus`, `buscar_en_piso`) con `isinstance` y reservas parciales en la cancha principal. | Agregar el nivel *Ala* el próximo semestre obligaría a reescribir la búsqueda; reservar cancha completa con una mitad ocupada dejaría media cancha reservada por error. | `dominio/espacios.py`: `NodoEspacio`, `ContenedorEspacio.buscar_disponibles()`, `RecursoReservable.buscar_disponibles()`, `CanchaDivisible.esta_libre()`, `.reservar()` |
| **Observer** | `RF-07`, `RF-31`, `RNF-14` | Que `CalendarioRecurso` importe e invoque directamente `CacheDisponibilidad` y `ListaDeEspera`. | Acoplamiento del dominio a adaptadores de infraestructura (violando arquitectura hexagonal) y riesgo de emitir avisos antes de confirmar o tras operaciones rechazadas. | `dominio/reservas.py`: `ObservadorCalendario`, `CalendarioRecurso.suscribir()`, `._emitir()`; `adaptadores/cache_y_colas.py`: `CacheDisponibilidad.al_ocuparse()`, `.al_liberarse()`; `dominio/lista_espera.py`: `ListaDeEspera` |
| **Caché (Cache-aside + TTL + invalidación)** | `RF-01`, `RNF-08`, `RNF-14`, `RNF-15` | Ir siempre al repositorio en cada consulta, o usar caché sin invalidación / usar la caché para confirmar reservas. | En el pico de 400 lecturas/s la BD se satura; sin invalidación los estudiantes ven franjas ya ocupadas hasta 60 s; decidir reservas desde caché generaría dobles reservas. | `adaptadores/cache_y_colas.py`: `CacheDisponibilidad.obtener()`, `.guardar()`, `.suscribir_en_arbol()`; `casos_de_uso/servicios.py`: `BuscarEspaciosDisponibles.ejecutar()` |
| **Cola de mensajes + ACK post-envío + DLQ** | `RF-23`, `RF-33`, `RNF-11` | Llamada síncrona directa al proveedor de SMS/correo y escritura directa de `Reservas` en `Pagos`. | Si cae el SMS de Campus Sur la reserva falla (incidente real) o los avisos se pierden; si falla `Pagos` se bloquean las cancelaciones. | `adaptadores/cache_y_colas.py`: `ColaDeMensajes` (`publicar()`, `recibir()`, `confirmar()`, `vencer_visibilidad()`), `TrabajadorNotificaciones.procesar_uno()`, `TrabajadorPagos.procesar_pendientes()` |
| **Idempotencia distribuida (`Idempotency-Key`)** | `RF-35`, `RNF-10` | Guardar claves en memoria local de cada servidor o confiar en que la red no pierda respuestas. | Reintentar un cobro cuya respuesta se perdió en la red (o tras caer una instancia API) genera cargos duplicados/triples en la tarjeta del estudiante. | `adaptadores/http_y_balanceador.py`: `AlmacenIdempotenciaCompartido.verificar()`, `.registrar()`; `InstanciaAPI._manejar_v2()` (`POST /v2/pagos`, `POST /v2/reservas`) |
| **Versionado simultáneo (`/v1/` y `/v2/`)** | `RF-34` | Modificar `/v1/` cambiando `"hora": int` por `"inicio"` + `"duracion_min"`, o duplicar bases de datos por versión. | El 50% de estudiantes con la app sin actualizar dejaría de poder reservar, o ambas versiones no verían las reservas mutuas generando dobles reservas. | `adaptadores/http_y_balanceador.py`: `InstanciaAPI._manejar_v1()`, `._manejar_v2()`; `dominio/valores.py`: `FranjaHoraria.desde_hora_entera()`, `.desde_texto()` |
| **Balanceo + Servidores sin estado** | `RNF-10`, `RNF-13` | Un único servidor con estado en `self` (como `ReservaUFacade` del PSet 2) o sesiones pegajosas. | La caída de un servidor a las 7:12 deja ReservaU 40 min fuera de servicio, y un reintento dirigido a otra instancia cobraría dos veces. | `adaptadores/http_y_balanceador.py`: `BalanceadorRoundRobin.enviar()`, `InstanciaAPI.health_check()`, `.caer()`, `.manejar()` |
| **Clave de partición (`hash(recurso_id)`)** | `RNF-16` | Particionar por `sede_id` o mantener una tabla única sin sharding por 5 años. | Hotspots en la sede más grande, rebalanceo manual al sumar 2 sedes nuevas y degradación en la consulta más frecuente (disponibilidad por recurso y fecha). | Justificado a nivel arquitectónico en esta sección y en `ARQUITECTURA_PRODUCCION_ReservaU_v3.pdf` *(no implementado en Python según indicación del enunciado)* |
| **Réplicas de lectura + CDN** | `RNF-14`, `RNF-15`, `RNF-16` | Dirigir todas las lecturas, reportes semanales y fotos/mapas a la BD primaria y servidores API. | Contención en la primaria durante el pico de 430 RPS, degradación al ejecutar reportes de 5 años y saturación de ancho de banda sirviendo imágenes estáticas. | Justificado a nivel arquitectónico en esta sección y en `ARQUITECTURA_PRODUCCION_ReservaU_v3.pdf` *(no implementado en Python según indicación del enunciado)* |

---

## 5. Entregables incluidos en `psets/pset-03/`

* **Documentación (7 PDFs):**
  1. `REQUERIMIENTOS_ReservaU_v3.pdf`
  2. `MODELO_DOMINIO_Y_CONTEXTOS_ReservaU_v3.pdf`
  3. `CASOS_DE_USO_Y_FLUJOS_ReservaU_v3.pdf`
  4. `ARQUITECTURA_PRODUCCION_ReservaU_v3.pdf`
  5. `ARQUITECTURA_HEXAGONAL_ReservaU_v3.pdf`
  6. `SECUENCIA_CANCELAR_ReservaU_v3.pdf`
  7. `ESTADOS_OFERTA_ESPERA_ReservaU_v3.pdf`
* **Implementación (`psets/pset-03/implementacion/`):**
  * `dominio/` (`valores.py`, `politicas.py`, `reservas.py`, `espacios.py`, `lista_espera.py`, `pagos.py`)
  * `casos_de_uso/` (`puertos.py`, `servicios.py`)
  * `adaptadores/` (`repositorios.py`, `cache_y_colas.py`, `servicios_externos.py`, `http_y_balanceador.py`)
  * `simulacion.py` (ejecuta los **11 escenarios obligatorios** únicamente mediante solicitudes HTTP simuladas al balanceador)
  * `Dockerfile`

---

## 6. Ejecución con Docker

Desde la carpeta `psets/pset-03/implementacion/`:

```bash
docker build -t reservau-v3 .
docker run reservau-v3
```

El contenedor finaliza con código de salida `0` imprimiendo paso a paso los 11 escenarios verificados y la comparación línea por línea entre `RepositorioReservasEnMemoria` y `RepositorioReservasSQLite`.
