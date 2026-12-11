# PSet 3: ReservaU a Escala — Arquitectura, Escalabilidad y Decisiones de Diseño

## 1. Evolución del Diseño: ¿Qué pasó con la `Facade` del PSet 2?
En el PSet 2, `ReservaFacade` concentraba en una sola clase las validaciones de dominio, el acceso a listas en memoria, el bloqueo `threading.Lock()` y el envío directo de notificaciones. Al migrar hacia **Arquitectura Hexagonal** en el PSet 3 (`RNF-09`), esa clase se descompuso en tres responsabilidades estrictamente separadas:
1. **Invariantes y reglas de negocio** $\rightarrow$ movidas a los **Agregados del Dominio** (`CalendarioRecurso`, `NodoEspacio`, `Solicitante` y `Garantia`), garantizando atomicidad sin depender de infraestructura.
2. **Orquestación de flujos** $\rightarrow$ reemplazada por **Casos de Uso explícitos** en `ServiciosReservaU` (`casos_de_uso/servicios.py`), que coordinan dominio y puertos sin estado interno (`stateless`).
3. **Infraestructura y protocolos** $\rightarrow$ extraída hacia **Adaptadores** (`InstanciaAPI`, `BalanceadorCarga`, `RepositorioEnMemoria`, `RepositorioSQLite`, `ColaMensajesSimulada` y `PasarelaPagosSimulada`).

---

## 2. Estimación de Tráfico y Dimensionamiento en Minuto Pico (`RNF-06`)
* **Usuarios activos en ventana crítica (07:00 – 08:00):** $12\,000$ estudiantes.
* **Tráfico total por estudiante en esa hora:** $20\text{ consultas} + 1.5\text{ reservas} = 21.5\text{ solicitudes/estudiante}$.
* **Volumen total en la hora de inscripciones:**
  $$12\,000 \times 21.5 = 258\,000\text{ solicitudes/hora}$$
* **Tráfico en el minuto pico (10% del volumen horario):**
  $$258\,000 \times 0.10 = 25\,800\text{ solicitudes/minuto}$$
* **Tasa de llegada por segundo en el minuto pico:**
  $$\frac{25\,800\text{ solicitudes}}{60\text{ segundos}} = \mathbf{430\text{ solicitudes/segundo (req/s)}}$$
* **Cálculo de servidores necesarios con tolerancia a fallos ($N - 1$):**
  * Cada instancia soporta hasta **$500\text{ req/s}$**.
  * Con $1$ servidor ($500\text{ req/s}$), un fallo deja $0\text{ req/s}$ (caída total, incidente de las 7:12).
  * Con $2$ servidores ($1\,000\text{ req/s}$), si $1$ cae quedan $500\text{ req/s}$ (margen operativo muy estrecho del 14%).
  * Se despliegan **3 servidores de aplicación activos** ($3 \times 500 = 1\,500\text{ req/s}$): ante la caída de $1$ servidor, los $2$ restantes proveen **$1\,000\text{ req/s}$** ($> 2.3\times$ el pico de $430\text{ req/s}$), absorbiendo el tráfico sin degradación.

---

## 3. Balanceo de Carga y Alta Disponibilidad (`RNF-06`)
* **Algoritmo elegido:** **Least Connections** en producción (y *Round-Robin* con *health checks* en la simulación). Dado que las consultas de disponibilidad en caché tardan $< 5\text{ ms}$ mientras que las reservas con cobro de garantía en pasarela tardan $\sim 150\text{ ms}$, *Least Connections* evita saturar un servidor que esté esperando respuestas de red.
* **¿Qué pasa si se cae el balanceador y cómo evitar que sea un SPOF?**
  * Si existe un único balanceador y falla, todo ReservaU queda inaccesible aunque los 3 servidores de aplicación estén sanos.
  * **Solución:** Desplegar una pareja de balanceadores en configuración **Activo / Pasivo con IP Flotante (VRRP / Keepalived)** o un balanceador gestionado multi-zona (AWS ALB / Cloudflare Load Balancer) con *health checks* cada 5 segundos hacia `GET /health`. Si el nodo activo deja de responder, el pasivo asume la IP virtual en $< 3\text{ segundos}$.

---

## 4. Clave de Partición (Sharding) de la Tabla `reservas`
* **Clave elegida:** **`recurso_id`** (hash consistente sobre el identificador del recurso).
* **Justificación por uniformidad de distribución:**
  * Aunque los recursos más populares (canchas nocturnas) reciben más tráfico que los balones, el acceso a nivel de recurso permite aislar el agregado `CalendarioRecurso` en un único *shard*, garantizando transacciones locales ACID para validar solapamientos y el límite de 2 reservas/día sin bloqueos distribuidos entre shards. (Para evitar *hot-shards* extremos en una cancha muy demandada, puede usarse clave compuesta `(recurso_id, anio_mes)`).
* **Comportamiento de las 3 consultas frecuentes:**
  1. **Disponibilidad de un recurso en una fecha:** **1 solo shard** (dirigida directamente por `recurso_id`).
  2. **"Mis reservas" de un estudiante:** **Scatter-gather** entre shards (mitigado leyendo de réplicas de lectura indexadas por `(solicitante_id, fecha)`).
  3. **Reporte semanal de ocupación por sede:** **Scatter-gather** analítico ejecutado exclusivamente sobre réplicas de lectura (o vista materializada semanal), sin tocar el nodo primario.
* **Impacto al sumar 2 nuevas sedes el próximo año:**
  * Con **Consistent Hashing** sobre `recurso_id`, al añadir nuevos shards para las 2 sedes adicionales solo se reubica $\frac{1}{K}$ de las claves existentes (donde $K$ es el número total de shards), evitando reescribir toda la tabla de historial de 5 años.

---

## 5. Réplicas de Lectura y Consistencia *Read-Your-Writes*
| Operación / Consulta | Nodo Destino | Justificación |
| :--- | :--- | :--- |
| **Verificación previa a reservar (`RNF-08`)** | **Primaria** | Nunca puede leer datos desactualizados de una réplica ni de la caché; exige consistencia fuerte para evitar dobles reservas y respetar el límite de 2/día. |
| **Disponibilidad de recurso (en *cache miss*)** | **Primaria** (o réplica síncrona) | Alta frecuencia; se sirve desde Redis (*cache-aside*) y en *miss* consulta la primaria para repoblar la caché con el estado más reciente. |
| **"Mis reservas" de un estudiante** | **Réplica de lectura** | Consulta de historial personal; tolera desfase de milisegundos excepto justo después de crear/cancelar una reserva. |
| **Reporte semanal por sede** | **Réplica de lectura** | Consulta pesada de agregación sobre 5 años de historial; aislarla en réplicas protege la latencia transaccional de la primaria. |

* **¿Cómo garantizar *Read-Your-Writes* tras reservar?**
  1. La respuesta HTTP `201 Created` ya incluye el objeto completo de la reserva recién creada para que la app móvil lo renderice localmente sin releer.
  2. Si el usuario recarga "Mis reservas" dentro de los **5 segundos** posteriores a una escritura, el cliente envía un token de versión o cabecera de lectura reciente que enruta temporalmente esa consulta al **nodo primario**.

---

## 6. Estrategia de Caché y CDN (`RNF-07`, `RNF-08`)
* **¿Qué se cachea, estrategia y TTL?**
  * Se cachean los resultados de consultas de disponibilidad (`disp:{nodo_id}:{fecha}:{inicio}:{duracion}`) en Redis bajo estrategia **Cache-Aside** con un **TTL de 60 segundos**.
* **¿Por qué invalidar por evento además de usar TTL?**
  * El TTL de 60 s actúa como red de seguridad ante fallos de red, mientras que la **invalidación inmediata por evento (`ocupada` / `liberada`)** elimina la ventana de datos obsoletos justo cuando se reserva o cancela una franja, evitando que otros estudiantes vean libre una cancha que acaba de ocuparse.
* **¿Qué sirve el CDN y por qué no la caché de aplicación?**
  * El **CDN** sirve las **fotos de los espacios y los mapas estáticos de los edificios** (archivos pesados e idénticos para todos los usuarios). Servir imágenes desde el borde (Edge) descarga el ancho de banda y la CPU de los servidores de aplicación y evita saturar la memoria RAM de Redis con blobs binarios.

---

## 7. Observer en Proceso vs. Cola de Mensajes Asíncrona (`RNF-04`)
| Evento | Mecanismo | Justificación (Fallo y Multi-Servidor) |
| :--- | :--- | :--- |
| **`ocupada` / `liberada` $\rightarrow$ Invalidación de caché** | **Observer en proceso** (disparado tras mutar `CalendarioRecurso` hacia cliente Redis compartido) | Debe ejecutarse inmediatamente al confirmar el cambio en el mismo flujo de escritura para invalidar Redis antes de responder al cliente. |
| **`liberada` $\rightarrow$ Lista de espera (generar oferta 15 min)** | **Dominio / Observer síncrono dentro del agregado** | La transición de liberar la franja y adjudicar la oferta al primero de la fila forma parte de la misma invariante de estado del calendario. |
| **Envío de avisos SMS / Email** | **Cola de mensajes (`ColaNotificaciones`) + Worker + DLQ** | Si el proveedor SMS de Campus Sur cae, un Observer síncrono haría fallar o bloquear la reserva (`RNF-04`). La cola absorbe el fallo, reintenta 3 veces en otro worker y envía a DLQ sin perder el aviso. |
| **Resultado de cancelación $\rightarrow$ Contexto de Pagos** | **Cola de mensajes (`ColaPagos`)** | Desacopla los Bounded Contexts `Reservas` y `Pagos` (`RF-23`); si el servicio de Pagos está en mantenimiento o en otro servidor, la cancelación de cancha se completa igual y el reembolso/retención se procesa de forma confiable. |

---

## 8. Contrato API REST (`/v1/` y `/v2/`) e Idempotencia (`RF-24`, `RNF-03`)
* **¿Qué cambio obligó a crear `/v2/`?**
  * El requisito de Biblioteca (`RF-02`) de reservar salas en bloques de **30, 60 o 90 minutos** iniciando a las `:00` o `:30` (`"inicio": "18:30", "duracion_min": 90`), incompatible con el esquema entero `"hora": 18` de `/v1/`. Crear `/v2/` junto con un adaptador de compatibilidad permite que la mitad de estudiantes con la app antigua siga operando todo el semestre sin romper contratos.

| Método | Ruta | Cuerpo (JSON) | Respuestas posibles | Idempotente |
| :--- | :--- | :--- | :--- | :--- |
| `GET` | `/v1/disponibilidad` | `{"nodo_id", "fecha", "hora"}` | `200 OK`, `400`, `404` | Sí |
| `POST` | `/v1/reservas` | `{"recurso_id", "solicitante_id", "fecha", "hora"}` | `201 Created`, `400`, `403`, `409` | Sí (con `Idempotency-Key`) |
| `GET` | `/v1/reservas/{id}` | — | `200 OK` (`"hora": 18`), `404` | Sí |
| `GET` | `/v2/disponibilidad` | `{"nodo_id", "fecha", "inicio", "duracion_min"}` | `200 OK`, `400`, `404` | Sí |
| `POST` | `/v2/reservas` | `{"recurso_id", "solicitante_id", "fecha", "inicio", "duracion_min"}` | `201 Created`, `400`, `403`, `409`, `422` | **Sí** (`Idempotency-Key`) |
| `GET` | `/v2/reservas/{id}` | — | `200 OK` (`"inicio"`, `"duracion_min"`), `404` | Sí |
| `POST` | `/v2/reservas/recurrentes` | `{"recurso_id", "solicitante_id", "sede", "fecha", "inicio", "duracion_min", "semanas"}` | `201 Created`, `400`, `403`, `409` | No |
| `POST` | `/v2/reservas/{id}/cancelar` | `{"es_admin": bool}` | `200 OK`, `400`, `404` | No |
| `POST` | `/v2/lista-espera` | `{"recurso_id", "solicitante_id", "fecha", "inicio", "duracion_min"}` | `201 Created`, `400`, `409` | No |
| `POST` | `/v2/ofertas/{id}/aceptar` | `{"recurso_id", "solicitante_id"}` | `200 OK`, `404`, `409`, `410 Gone` | No |
| `POST` | `/v2/pagos` | `{"pagador_id", "monto", "moneda"}` | `201 Created`, `400`, `422` | **Sí** (`Idempotency-Key`) |

---

## 9. Tabla de Decisiones de Arquitectura

| Decisión | Requerimiento que la justifica | Alternativa que descartaste | Qué se rompe sin ella | Clases y métodos |
| :--- | :--- | :--- | :--- | :--- |
| **Arquitectura Hexagonal** | `RNF-09` (Migrar de memoria a BD y cambiar SMS sin tocar reglas) | Arquitectura en 3 capas acoplada a ORM/SQL | Cambiar SQLite por PostgreSQL o el proveedor SMS obligaría a reescribir casos de uso y pruebas de dominio. | `dominio/*`, `casos_de_uso/puertos.py`, `adaptadores/*` |
| **Agregado `CalendarioRecurso`** | `RF-19`, `RF-20`, `RNF-01`, `RNF-05` (2 reservas/día, cancha divisible) | Validar en el caso de uso con consultas sueltas | Condiciones de carrera permiten 3 reservas en el mismo día o reservar cancha completa con una mitad ocupada. | `CalendarioRecurso.reservar()`, `validar_puede_reservar()`, `cancelar()` |
| **Agregado `Solicitante`** | `RF-07` (Suspensión 7 días por 3 no-shows mensuales) | Contadores dispersos en tablas de reservas | Un estudiante suspendido podría seguir reservando en otras sedes o recursos. | `Solicitante.registrar_no_show()`, `esta_suspendido()` |
| **Agregado `Garantia` (Pagos)** | `RF-22`, `RF-23` (Contabilidad aislada de Finanzas) | Guardar estado financiero dentro de `Reserva` | Acopla el ciclo de vida de Reservas con Finanzas y rompe la separación de contextos delimitados. | `Garantia.reembolsar()`, `Garantia.retener()` |
| **Composite (`NodoEspacio`)** | `RF-17`, `RF-18` (Búsqueda por nivel y futuras *Alas*) | Consultas SQL separadas con `if/else` por nivel | Agregar el nivel *Ala* el próximo semestre obligaría a reescribir toda la lógica de búsqueda. | `NodoEspacio`, `ContenedorEspacio`, `RecursoReservable`, `CanchaDivisible.buscar_disponibles()` |
| **Observer** | `RNF-07` (Invalidación inmediata de caché tras mutación) | Esperar únicamente a que expire el TTL de 60s | Los estudiantes verían como libres franjas que acaban de ser reservadas durante hasta 1 minuto. | `CalendarioRecurso.suscribir()`, `_notificar()`, `CacheAsideDisponibilidad.invalidar_recurso()` |
| **Caché (Cache-Aside + TTL)** | `RNF-06`, `RNF-07`, `RNF-08` (20 consultas por usuario en pico) | Consultar la BD primaria en cada lectura | La base de datos colapsaría bajo el 93% de tráfico de lectura en el minuto pico. | `CacheAsideDisponibilidad.obtener()`, `guardar()`, `ServiciosReservaU.buscar_disponibilidad()` |
| **Cola de Mensajes + DLQ** | `RF-23`, `RNF-04` (Caída SMS Sur y comunicación a Pagos) | Llamadas HTTP síncronas al proveedor SMS y a Pagos | Una caída del proveedor de SMS abortaría reservas válidas o perdería avisos sin reintento. | `ColaMensajesSimulada`, `WorkerNotificaciones`, `WorkerPagos` |
| **Idempotencia (`Idempotency-Key`)** | `RNF-03` (Incidente triple cobro por reintentos de red) | Confiar en que el cliente no reintente | Pérdidas de paquetes en red generan múltiples cargos de $5 USD en la tarjeta del estudiante. | `AlmacenIdempotenciaCompartido`, `PasarelaPagosSimulada.cobrar()`, `InstanciaAPI.manejar_http()` |
| **Versionado REST (`/v1/` y `/v2/`)** | `RF-24` (Coexistencia app antigua y bloques de 30/60/90 min) | Romper `/v1/` forzando actualización inmediata | La mitad de los estudiantes quedaría bloqueada sin poder usar ReservaU durante el semestre. | `InstanciaAPI._parse_franja_v1()`, `_parse_franja_v2()`, `FranjaHoraria.to_dict_v1()` |
| **Balanceo de Carga Stateless** | `RNF-06` (Pico de 430 req/s y tolerancia a caída de nodo) | Servidor único con estado en memoria local | La caída de un nodo tira todo el servicio y pierde sesiones/claves de idempotencia. | `BalanceadorCarga.enviar_http()`, `InstanciaAPI.health_check()` |
| **Clave de Partición (`recurso_id`)** | Escalabilidad a 5 años y +2 sedes | Tabla monolítica sin particionar o particionar por fecha | Las consultas de disponibilidad degradarían con millones de registros históricos. | `RepositorioSQLite` / diseño Sharding por `recurso_id` |
| **Réplicas de Lectura** | Separación de lecturas analíticas vs escrituras críticas | Enviar reportes semanales al nodo primario | Los reportes semanales bloquearían o ralentizarían las reservas en hora pico. | `ServiciosReservaU.reservar()` (Primaria) vs consultas históricas (Réplica) |