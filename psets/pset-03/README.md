# ReservaU v3: PSet 3, ReservaU a escala

**Autor:** Juan David Espinosa
**Materia:** Diseño de Sistemas

## 1. Decisiones de escalabilidad

### 1.1 Estimación

**Datos del enunciado**

- Estudiantes que abren la app el día de inscripciones, entre las 7:00 y las 8:00: 12,000
- Consultas de disponibilidad por estudiante: 20
- Reservas por estudiante (promedio): 1.5
- Tráfico que llega en el minuto pico: 10 % del tráfico de esa hora
- Capacidad de un servidor de aplicación: 500 solicitudes por segundo

**Solicitudes en la hora pico**

|         Tipo         |      Cálculo     | Solicitudes |
|----------------------|------------------|-------------|
|       Consultas      |   12,000 × 20    |   240,000   |
|       Reservas       |   12,000 × 1.5   |    18,000   |
| **Total en la hora** | 240,000 + 18,000 | **258,000** |

**Solicitudes por segundo en el minuto pico**

- Solicitudes en el minuto pico: 258,000 × 0.10 = **25,800 solicitudes/minuto**
- Solicitudes por segundo: 25,800 / 60 = **430 solicitudes/segundo**

**Servidores necesarios si uno se cae**

- Servidores para atender la carga: ⌈430 / 500⌉ = ⌈0.86⌉ = **1 servidor** (al 86 % de su capacidad)
- Para tolerar la caída de uno se necesita uno más (N + 1): 1 + 1 = **2 servidores**
- Con 2 servidores, si uno se cae, el otro atiende las 430 solicitudes por segundo, que están por debajo de su límite de 500.

Aun así, ReservaU corre con **3 servidores** detrás del balanceador:

- **Funcionamiento normal:** cada servidor recibe 430 / 3 ≈ 143 solicitudes por segundo (29 % de su capacidad).
- **Con uno caído:** los dos restantes reciben 430 / 2 = 215 solicitudes por segundo cada uno (43 %), así que un pico mayor al estimado no los satura.
- **Con dos caídos:** el último servidor todavía soporta las 430 solicitudes por segundo (86 %).

Es lo contrario de lo que pasó el año pasado: había un solo servidor, se cayó a las 7:12 y ReservaU estuvo fuera de servicio 40 minutos.

### 1.2 Balanceo

**Algoritmo elegido: round robin entre instancias sanas**

El balanceador (`BalanceadorCarga`) reparte las solicitudes por turno entre las 3 instancias de cada versión y salta las que están marcadas como caídas. Funciona así:

- **Revisión de salud:** consulta `/salud` (o `/v2/salud`) de cada instancia cada 10 segundos.
- **Salida del reparto:** una instancia sale después de 2 fallos seguidos, o de inmediato si lanza un error mientras atiende una petición.
- **Regreso:** vuelve al reparto después de 2 revisiones exitosas seguidas.
- **Reintentos:** si una instancia falla, una petición GET se reenvía a otra instancia. Un POST o DELETE se reenvía solo si trae `Idempotency-Key`, para no duplicar una reserva ni un cobro.

**Por qué round robin**

- **Las instancias son iguales:** todas tienen la misma capacidad (500 solicitudes por segundo) y el mismo código, así que no hace falta darle más peso a ninguna.
- **Las solicitudes cuestan parecido:** casi todo el tráfico son consultas de disponibilidad cortas (240,000 de 258,000 en la hora pico). Repartirlas por turno deja a cada instancia con una carga muy parecida.
- **Las instancias no guardan estado:** las claves de idempotencia, las listas de espera y las reservas viven en almacenes compartidos. Cualquier instancia puede atender cualquier petición, así que no hace falta que un estudiante vuelva siempre a la misma.

**Alternativas descartadas**

|             Alternativa              |                                        Por qué la descarté                                        |
|--------------------------------------|---------------------------------------------------------------------------------------------------|
| Menos conexiones (least connections) | Obliga a llevar la cuenta de conexiones abiertas por instancia. Con solicitudes cortas y parecidas el resultado sería casi igual que round robin, con más complejidad. |
|     Hash por IP (sticky sessions)    | En la universidad muchos estudiantes salen a internet por la misma IP (NAT del campus), así que una sola instancia recibiría a casi todos. Además no hace falta afinidad, porque no hay estado en las instancias. |
|         Round robin ponderado        | Solo sirve si los servidores tienen capacidades distintas, y los nuestros son iguales. |

**Qué pasa si se cae el balanceador**

Si hay un solo balanceador, se convierte en el nuevo punto único de falla. Aunque las 3 instancias estén sanas, ninguna solicitud llega a ellas y ReservaU queda fuera de servicio, igual que en el incidente de las 7:12. Tener varios servidores no sirve de nada si la única entrada se cae.

**Propuesta: par de balanceadores activo y pasivo con IP virtual**

- **Dos balanceadores con una sola IP virtual:** los clientes (la app vieja, la app nueva y Finanzas) apuntan siempre a esa IP. El balanceador activo la atiende y el pasivo queda en espera.
- **Heartbeat:** los dos se envían un heartbeat cada segundo. Si el pasivo deja de recibirlo durante unos pocos segundos, toma la IP virtual y empieza a repartir.
- **El cambio no pierde datos:** el balanceador no guarda datos de negocio. El estado de salud de las instancias se reconstruye con los siguientes health checks, y las reservas, las claves y las colas siguen en sus almacenes.
- **Peticiones en vuelo:** las que estaban pasando por el balanceador caído se pierden, y la app las reintenta. Reintentar un GET es seguro, y un POST o DELETE con `Idempotency-Key` también, porque la misma clave devuelve la respuesta guardada sin volver a reservar ni cobrar.

En la simulación, el par activo y pasivo no está implementado, pero aparece en el diagrama de arquitectura.

### 1.3 Clave de partición

**Clave propuesta: `id_sede`**

Cada sede (Campus Norte, Campus Sur y las que se sumen) tiene su propio shard con la tabla de reservas de sus espacios. Dentro de cada shard, la tabla se subdivide por año (particiones por rango sobre `fecha`) para manejar los 5 años de historial.

Un espacio pertenece siempre a una sola sede. Por eso todas las reservas de un recurso, es decir, todo su calendario, viven en el mismo shard. Eso permite que la verificación de disponibilidad y el registro de la reserva sean una sola transacción en la primaria de ese shard, sin coordinar varios shards. Es la misma regla que protege el agregado: nunca dos reservas solapadas y nunca más de 2 por estudiante en el mismo recurso el mismo día.

**Criterio 1: qué tan parejo reparte los datos**

El reparto no es perfectamente parejo: cada shard crece según cuántos espacios y estudiantes tenga su sede. Si Campus Norte tiene más canchas y salas que Campus Sur, su shard será más grande. Se acepta por tres razones:

- **Son pocos shards de tamaño conocido.** La universidad sabe cuántos espacios tiene cada sede, así que puede dimensionar cada shard desde el principio.
- **Las particiones por año evitan que un shard crezca sin límite.** Las consultas frecuentes solo tocan el año actual, y los años viejos se pueden archivar.
- **Si una sede crece mucho, se puede subdividir** en dos shards (por ejemplo, por edificio o por un hash de `id_recurso`) sin tocar las demás sedes.

**Criterio 2: consultas frecuentes**

|    Consulta (de más a menos frecuente)    | Con clave `id_sede` |                                 Por qué                            |
|-------------------------------------------|---------------------|--------------------------------------------------------------------|
| Disponibilidad de un recurso en una fecha |  **Un solo shard**  | El recurso pertenece a una sede; el enrutador sabe a qué shard ir. |
|      "Mis reservas" de un estudiante      |  **Scatter-gather** | Un estudiante puede reservar en varias sedes, así que hay que preguntar a todos los shards y unir los resultados. |
|   Reporte semanal de ocupación por sede   |  **Un solo shard**  | Toda la información de la sede está en su shard, y además en la partición del año actual. |

Dos de las tres consultas, incluida la más frecuente, van a un solo shard. "Mis reservas" queda en scatter-gather, pero el costo es bajo:

- Hoy son 2 shards y con las sedes nuevas serán 4. Preguntar en paralelo a 4 shards es poco.
- Se lee de las réplicas, no de las primarias.
- Si hiciera falta, se puede mantener una tabla auxiliar "reservas por estudiante" que se actualiza con cada reserva.

**Alternativas descartadas**

|          Clave       |   Reparto  | Disponibilidad |  Mis reservas  | Reporte por sede |             Por qué la descarté           |
|----------------------|------------|----------------|----------------|------------------|-------------------------------------------|
|    `id_estudiante`   |   Parejo   | Scatter-gather |    Un shard    |  Scatter-gather  | La consulta más frecuente quedaría en scatter-gather. Además, las reservas de un mismo recurso quedarían en varios shards, y no se podría verificar el solapamiento en una sola transacción. |
| hash de `id_recurso` | Muy parejo |    Un shard    | Scatter-gather |  Scatter-gather  | Reparte mejor, pero el reporte por sede tendría que consultar todos los shards, y agregar sedes obliga a redistribuir los datos. |

**Qué pasa cuando se suman las dos sedes nuevas**

- **Se crean dos shards nuevos**, uno por sede, cada uno con su primaria y sus réplicas. En total quedan 4.
- **Los datos existentes no se mueven:** el historial de 5 años de Norte y Sur se queda donde está. Solo se agrega una fila en la tabla de enrutamiento (sede → shard).
- **Las reservas de cada sede nueva van solo a su shard**, así que las sedes actuales no reciben carga extra.
- **"Mis reservas" pasa de preguntar a 2 shards a preguntar a 4.** Sigue siendo un fan-out pequeño.

En la simulación no hay sharding pero aparece en el diagrama de arquitectura. Lo que sí está implementado es el repositorio intercambiable (memoria o SQLite), que es el punto donde se conectaría un repositorio particionado.

### 1.4 Réplicas

Cada shard tiene una primaria, que recibe todas las escrituras, y 2 réplicas de lectura que se actualizan por replicación asíncrona. Normalmente las réplicas van menos de un segundo atrasadas respecto a la primaria. Si el atraso de una réplica supera los 5 segundos, se saca de la rotación de lecturas hasta que se ponga al día.

|                     Lectura                   |                              Lee de                           |          Por qué        |
|-----------------------------------------------|---------------------------------------------------------------|-------------------------|
|       **Verificación previa a reservar**      |                           **Primaria**                        | La reserva se confirma o se rechaza solo con el estado leído dentro de la misma transacción que la registra (RNF-13). Si se leyera de una réplica atrasada, la franja podría aparecer libre cuando ya está ocupada y habría dos reservas para la misma cancha y hora, que es lo que el agregado debe impedir. Por eso la verificación y el registro van juntos en la primaria del shard de la sede, con bloqueo de fila. |
| **Disponibilidad de un recurso en una fecha** |              **Réplica** (a través de la caché)               | Es la consulta más frecuente: unas 240,000 en la hora pico. Mandarla a la primaria la saturaría justo cuando más escrituras recibe. La disponibilidad que ve el estudiante puede tener hasta 20 segundos de antigüedad (RNF-12), y el atraso de la réplica es mucho menor. Además, este dato nunca decide si una reserva se confirma: si el estudiante vio "libre" y ya no lo está, recibe 409. |
|      **"Mis reservas" de un estudiante**      | **Réplica**, salvo justo después de que el estudiante escribe | Es una consulta de lectura que no decide nada, así que puede ir a las réplicas de cada shard (scatter-gather). La excepción es el momento justo después de que el estudiante reserva o cancela, que se explica abajo. |
|   **Reporte semanal de ocupación por sede**   |                           **Réplica**                         | Es una consulta pesada sobre toda una semana de una sede, y unos segundos de atraso no cambian el resultado. Ejecutarla en una réplica evita que compita con las reservas en la primaria. |

**Cómo ve un estudiante su propia reserva justo después de hacerla**

Con replicación asíncrona, si el estudiante reserva y en seguida abre "mis reservas", la réplica podría no tener todavía la reserva nueva. Para garantizar que siempre la vea (consistencia "leer lo que escribí"):

1. **La respuesta de la reserva ya trae la reserva.** `POST /v2/canchas/{id}/reservas` responde 201 con la reserva completa, así que la app la muestra de inmediato sin volver a consultar.
2. **Durante un tiempo, sus lecturas van a la primaria.** Cuando un estudiante reserva o cancela, la API guarda en el almacén compartido (Redis) una marca `escribio:{id_estudiante}` con un tiempo de vida de 30 segundos. Mientras esa marca exista, "mis reservas" de ese estudiante se lee de las primarias. Cuando vence, vuelve a las réplicas. Los 30 segundos son mucho más que el atraso máximo permitido de una réplica (5 segundos).
3. **La marca vive en el almacén compartido, no en la instancia.** Así funciona aunque la siguiente petición del estudiante la atienda otra instancia de la API, porque los servidores no tienen estado.
4. **La caché también se actualiza.** El evento "ocupada" invalida la caché de esa fecha (RNF-12), así que la disponibilidad tampoco muestra el dato viejo.

En la simulación no hay réplicas: el repositorio en memoria o en SQLite es una sola base de datos, pero, sí aparece en el diagrama de arquitectura.

### 1.5 Caché y CDN

**Qué se cachea**

Solo la **disponibilidad**: la respuesta a "¿está libre este espacio en esta fecha y franja?". La clave de cada entrada es `(espacio, fecha, franja)` y el valor es libre u ocupado. La implementación es `CacheDisponibilidad`.

No se cachea nada que decida o que deba estar exacto en el momento: ni la confirmación de una reserva, ni las garantías, ni "mis reservas". La verificación previa a reservar siempre lee el estado real dentro de la transacción (RNF-13).

**Estrategia: cache-aside**

1. La fachada pregunta primero a la caché.
2. Si la entrada existe y no ha vencido, la caché responde (acierto).
3. Si no existe o venció, se consulta al espacio o al repositorio, se guarda el resultado en la caché y se responde (fallo).

En el escenario 5 de la simulación, de 50 consultas iguales solo 1 llega al repositorio y la caché responde las otras 49.

En producción la caché vive en Redis, compartida por las 3 instancias de la API, para que todas vean las mismas entradas y la misma invalidación.

**Tiempo de vida: 20 segundos**

Es el máximo de desactualización que se acepta para la disponibilidad que ve un estudiante (RNF-12). Es lo bastante corto para que el dato no envejezca mucho y lo bastante largo para absorber las ráfagas de consultas iguales del minuto pico.

**Por qué invalidar además de usar un tiempo de vida**

Cada mecanismo cubre un problema que el otro no resuelve:

- **Solo con tiempo de vida**, después de cada reserva o cancelación la caché seguiría mostrando el dato viejo hasta 20 segundos. En el minuto pico, muchos estudiantes verían "libre" una franja recién ocupada, intentarían reservarla y recibirían 409. Eso genera frustración y solicitudes inútiles. Al revés, una franja recién liberada seguiría apareciendo ocupada y nadie la reservaría.
- **Con invalidación**, la caché se suscribe a los eventos "ocupada" y "liberada" del calendario (Observer), y la fachada también la invalida al aplicar un bloqueo. Cada cambio borra las entradas de esa fecha, así que la siguiente consulta va al repositorio y ya ve el dato nuevo. En el escenario 5, la consulta posterior a la reserva devuelve el dato actualizado.
- **Se invalida toda la fecha, no una sola entrada**, porque la búsqueda funciona a cualquier nivel del árbol (campus, edificio, piso, sala). Una reserva en una cancha cambia también el resultado de la búsqueda en el campus que la contiene. Borrar todas las entradas de la fecha cubre todos esos niveles sin calcular cuáles se ven afectados.
- **El tiempo de vida queda como red de seguridad** para los cambios que no pasan por un evento: un evento que se pierde, un cambio hecho directamente en la base de datos o un error. Pase lo que pase, ninguna entrada vive más de 20 segundos. Además, evita que la caché crezca sin límite con entradas que nadie vuelve a consultar.

**Qué sirve el CDN**

La **foto y el mapa del edificio** que aparecen en la página de cada espacio. Son archivos estáticos, iguales para todos los usuarios y que casi nunca cambian. El CDN los guarda en servidores cercanos a los estudiantes y los sirve sin pasar por ReservaU. Los archivos tienen un nombre versionado (por ejemplo, `mapa-biblioteca-v3.png`), así que pueden tener un tiempo de vida largo, de días. Cuando se actualiza una imagen, cambia el nombre y el CDN pide la nueva al almacenamiento de objetos.

**Por qué el CDN y no la caché para las imágenes**

- **El peso:** una imagen pesa cientos de kilobytes y una entrada de disponibilidad apenas unos bytes. Guardar fotos y mapas en Redis llenaría su memoria con datos que nunca cambian.
- **El recorrido:** aunque las imágenes estuvieran en la caché, cada descarga pasaría por el balanceador y por los servidores de aplicación. Eso consumiría parte de las 500 solicitudes por segundo de cada servidor, que están reservadas para consultas y reservas. El CDN atiende esas descargas antes de que lleguen a nuestra infraestructura.
- **La cercanía:** el CDN tiene servidores distribuidos cerca de los usuarios. Nuestra caché está en el mismo centro de datos que los servidores.

**Y al revés, el CDN no sirve para la disponibilidad:** cambia con cada reserva, debe invalidarse con cada evento y su antigüedad no puede pasar de 20 segundos. Un CDN está pensado para contenido estático y no se puede invalidar con esa precisión.

En la simulación la caché está implementada en memoria (`CacheDisponibilidad`). El CDN no se implementa pero aparece en el diagrama de arquitectura.

### 1.6 Observer o cola

|          Evento          |                  Quién lo publica                     | Quién lo recibe | Mecanismo |
|--------------------------|-------------------------------------------------------|-----------------|-----------|
|     **Franja ocupada**   |    `Calendario`, después de registrar una reserva     | `CacheDisponibilidad` (invalida la fecha) y `ListaEsperaConPlazo` (cierra las ofertas de esa franja) | **Observer** en el mismo proceso |
|    **Franja liberada**   | `Calendario`, después de una cancelación o un no-show | `CacheDisponibilidad` (invalida la fecha) y `ListaEsperaConPlazo` (crea la oferta de 15 min) | **Observer** en el mismo proceso |
| **Aviso al estudiante** (confirmación, cancelación, anulación, oferta, oferta vencida, cobro, reembolso, retención) | Fachada, lista de espera y trabajador de cobros | `TrabajadorNotificaciones` → proveedor de correo o SMS | **Cola de notificaciones** |
| **Cobro de la garantía** |   Fachada, al confirmar la reserva de un estudiante   | `TrabajadorCobros` (contexto Pagos) → pasarela | **Cola de cobros** |
| **Resultado de la reserva** (`a_tiempo`, `anulacion`, `no_show`) | Fachada, al cancelar, anular, bloquear o desplazar | `TrabajadorCobros` (contexto Pagos), que reembolsa, retiene o anula la garantía | **Cola de cobros** |

El bloqueo de canchas no publica un evento: la fachada invalida la caché directamente al terminar de aplicar el bloqueo.

**Por qué "ocupada" y "liberada" van con Observer**

- **Los receptores son rápidos y viven en el mismo proceso.** Invalidar la caché y actualizar la lista de espera son operaciones en memoria (en producción, en Redis), sin llamadas a sistemas externos lentos. Hacerlas en la misma solicitud es barato.
- **Necesitan el dato al instante.** La caché debe quedar invalidada antes de la siguiente consulta (RNF-12), y la oferta debe crearse en cuanto se libera la franja. Una cola agregaría demora sin aportar nada.
- **El calendario publica siempre después de cambiar el estado, y una operación rechazada no publica nada.** Por eso, si un receptor falla, la reserva o la cancelación ya quedó registrada y no se pierde. Lo que puede fallar es el efecto secundario:
  - Si falla la caché, el dato viejo vive como máximo 20 segundos, porque el tiempo de vida es la red de seguridad. Además, la reserva nunca se decide con la caché.
  - Si falla la lista de espera, la oferta no se crea en ese momento, pero la lista vuelve a revisar el estado en el siguiente evento o consulta.
- **Si el receptor estuviera en otro servidor:** con 3 instancias, el Observer corre en la instancia que hizo el cambio, pero la caché y las listas de espera viven en un almacén compartido. La instancia que reservó actualiza el estado que leen las otras dos, así que no hace falta que el aviso viaje entre servidores. Si algún día la lista de espera se convirtiera en un servicio aparte, esos eventos tendrían que pasar a una cola.

**Por qué los avisos van por una cola**

- **El proveedor de correo o SMS es externo, lento y puede caerse.** Es justo el incidente de la semana pasada: con el envío dentro de la misma operación, la caída del proveedor hizo que la app devolviera error aunque la reserva quedara registrada. Los estudiantes reintentaron y recibieron "hora ocupada" por su propia reserva.
- **Con la cola, la reserva se confirma igual (201) y el aviso queda guardado.** El trabajador lo reintenta hasta 3 veces y, si sigue fallando, lo pasa a la cola de mensajes muertos para que alguien lo revise. Ningún aviso se pierde (RNF-11).
- **Si el trabajador falla:** solo confirma un aviso después de enviarlo. Si se cae a la mitad, el aviso sigue en la cola y se vuelve a intentar. En el peor caso el estudiante recibe un mensaje dos veces, que es preferible a no recibirlo.
- **Si el trabajador está en otro servidor:** en producción la cola es un broker persistente, así que los trabajadores pueden correr en procesos o servidores distintos de la API. Si se cae la instancia que encoló el aviso, el aviso sigue en el broker.

**Por qué los cobros y los resultados van por una cola**

- **Pagos es otro contexto y no debe recibir escrituras de Reservas.** Reservas solo encola el `idReserva` y el monto, o el resultado. Nunca modifica la garantía; eso lo hace el trabajador de cobros dentro de Pagos.
- **La pasarela es externa y puede perder respuestas.** Si el cobro estuviera en la misma operación, una respuesta perdida dejaría la reserva en duda o haría que la app reintentara y cobrara de nuevo, que es el incidente del triple cobro.
- **Si el trabajador falla o la pasarela no responde:** la solicitud queda al frente de la cola con sus intentos registrados y se reintenta con la misma clave de idempotencia (`cobro-reserva-{id}`). Así la pasarela devuelve la misma transacción en lugar de cobrar otra vez (RNF-7). Después de 3 fallos, la solicitud pasa a la cola de revisión. La reserva o la cancelación no se ven afectadas.
- **Si el trabajador está en otro servidor:** como la garantía se busca por `idReserva` en su propio repositorio, el trabajador no necesita los objetos de Reservas en memoria. Puede correr en cualquier servidor que lea la cola.

En la simulación, las dos colas están en memoria y la fachada las procesa al final de cada solicitud (`procesar_avisos()` y `procesar_pagos()`), para que la salida sea determinista. En producción serían brokers persistentes consumidos por trabajadores en procesos aparte, como muestran los diagramas de arquitectura y hexagonal.

### 1.7 Contrato REST

**Convenciones**

- **Prefijos:** las rutas sin prefijo o con `/v1/` las atiende la app vieja. Las rutas con `/v2/` las atiende la app nueva.
- **Cuerpos:** todos son JSON. `usuario` es el id entero del usuario, `fecha` va en formato `AAAA-MM-DD` y `hora` es un entero de 0 a 22.
- **Respuestas que puede dar cualquier endpoint:**
  - `404` si la ruta o el id no existen.
  - `502` si la instancia que atendía falló y la petición no se podía reintentar.
  - `503` si no queda ninguna instancia sana. Estos dos últimos los responde el balanceador.
- **Idempotencia:**
  - Los GET son idempotentes por naturaleza.
  - En `/v2/`, todo POST y todo DELETE acepta la cabecera `Idempotency-Key`. La misma clave con el mismo método, ruta y cuerpo devuelve la respuesta guardada sin volver a ejecutar nada. La misma clave con algo distinto responde `422`. El almacén de claves es compartido por las 3 instancias de `/v2/`.
  - En `/v1/` no hay idempotencia: repetir un POST puede crear otra reserva.

**Endpoints de /v1/ (app vieja)**

| Método | Ruta | Cuerpo | Respuestas posibles | Idempotente |
|---|---|---|---|---|
| GET | `/v1/canchas/{id}/disponibilidad?fecha=&hora=` | — | `200` {espacio, fecha, hora, disponible} · `400` fecha u hora inválidas · `404` | Sí |
| GET | `/v1/salas/{id}/disponibilidad?fecha=&hora=` | — | `200` {espacio, fecha, hora, disponible} · `400` · `404` | Sí |
| GET | `/v1/recursos/{id}/disponibilidad?fecha=&hora=` | — | `200` {espacio, fecha, hora, disponible} · `400` · `404` | Sí |
| POST | `/v1/canchas/{id}/reservas` | {usuario, fecha, hora} | `201` {id, cancha, usuario, fecha, hora, estado} · `400` datos inválidos · `403` tipo de usuario no válido · `404` · `409` suspendido, fuera del horario de la sede, ocupada o bloqueada | No |
| POST | `/v1/salas/{id}/reservas` | {usuario, fecha, hora} (1 hora) | `201` {id, sala, usuario, fecha, hora, estado} · `400` · `404` · `409` solapada | No |
| POST | `/v1/recursos/{id}/reservas` | {usuario, fecha, hora} | `201` {id, recurso, usuario, fecha, hora, estado} · `400` · `404` · `409` solapada o límite de 2 por día | No |
| DELETE | `/v1/reservas/{id}` | {usuario} | `200` {id, estado: Cancelada o No Show} · `400` · `404` · `409` no es el titular o ya no está activa | No (una segunda llamada no cambia nada, pero responde `409`) |
| DELETE | `/v1/salas/{id}/reservas/{id_reserva}` | {usuario} | `200` {id, estado} · `400` · `404` · `409` | No (igual que la anterior) |
| DELETE | `/v1/recursos/{id}/reservas/{id_reserva}` | {usuario} | `200` {id, estado} · `400` · `403` no es su reserva · `404` · `409` ya cancelada | No (igual que la anterior) |
| GET | `/v1/salas/{id}/reservas` | — | `200` {sala, reservas: [{id, usuario, fecha, hora, desde, hasta, estado}]} · `404` | Sí |
| GET | `/v1/salud` | — | `200` {estado: "ok"} | Sí |

**Endpoints de /v2/ (app nueva)**

| Método | Ruta | Cuerpo | Respuestas posibles | Idempotente |
|---|---|---|---|---|
| GET | `/v2/canchas/{id}/disponibilidad?fecha=&hora=` | — | `200` {espacio, fecha, hora, disponible} · `400` · `404` | Sí |
| GET | `/v2/salas/{id}/disponibilidad?fecha=&inicio=&duracion_min=` | — | `200` {espacio, fecha, inicio, duracion_min, fin, disponible} · `400` llega `hora`, o `inicio` o `duracion_min` son inválidos · `404` | Sí |
| GET | `/v2/recursos/{id}/disponibilidad?fecha=&hora=` | — | `200` {espacio, fecha, hora, disponible} · `400` · `404` | Sí |
| GET | `/v2/espacios/{id}/libres?fecha=&desde=&hasta=` | — | `200` {espacio, fecha, desde, hasta, libres: [{ruta, tipo, nombre}]} · `400` formato HH:MM inválido o `desde` no es anterior a `hasta` · `404` | Sí |
| POST | `/v2/canchas/{id}/reservas` | {usuario, fecha, hora} | `201` {id, cancha, usuario, fecha, hora, estado} · `400` · `403` · `404` · `409` · `422` clave reutilizada con otra petición | Sí, con `Idempotency-Key` |
| POST | `/v2/salas/{id}/reservas` | {usuario, fecha, inicio: "18:30", duracion_min: 30, 60 o 90} | `201` {id, sala, usuario, fecha, inicio, duracion_min, fin, estado} · `400` llega `hora`, inicio fuera de :00 o :30, duración inválida o fin después de medianoche · `404` · `409` solapada · `422` | Sí, con `Idempotency-Key` |
| POST | `/v2/recursos/{id}/reservas` | {usuario, fecha, hora} | `201` {id, recurso, usuario, fecha, hora, estado} · `400` · `404` · `409` solapada o límite de 2 por día · `422` | Sí, con `Idempotency-Key` |
| DELETE | `/v2/reservas/{id}` | {usuario} | `200` {id, estado} · `400` · `404` · `409` · `422` | Sí, con `Idempotency-Key` |
| DELETE | `/v2/salas/{id}/reservas/{id_reserva}` | {usuario} | `200` {id, estado} · `400` · `404` · `409` · `422` | Sí, con `Idempotency-Key` |
| DELETE | `/v2/recursos/{id}/reservas/{id_reserva}` | {usuario} | `200` {id, estado} · `400` · `403` · `404` · `409` · `422` | Sí, con `Idempotency-Key` |
| GET | `/v2/salas/{id}/reservas` | — | `200` {sala, reservas: [{id, usuario, fecha, inicio, duracion_min, fin, estado}]} · `404` | Sí |
| POST | `/v2/canchas/{id}/espera` | {usuario, fecha, hora} | `201` {cancha, usuario, fecha, hora, posicion} · `400` · `404` · `409` ya está en la fila · `422` | Sí, con `Idempotency-Key` |
| GET | `/v2/canchas/{id}/espera?fecha=&hora=` | — | `200` {cancha, fecha, hora, fila: [ids], oferta: {usuario, vence} o null} · `400` · `404` | Sí |
| POST | `/v2/canchas/{id}/espera/aceptar` | {usuario, fecha, hora} | `201` {id, cancha, usuario, fecha, hora, estado} · `400` · `404` · `409` sin oferta, oferta de otro, vencida o reserva rechazada · `422` | Sí, con `Idempotency-Key` |
| GET | `/v2/finanzas/reservas` | — | `200` {reservas: [{id, estado: Activa, Cancelada a tiempo, Anulada o No Show}]} | Sí |
| GET | `/v2/finanzas/reservas/{id}` | — | `200` {id, estado} · `404` | Sí |
| GET | `/v2/pagos` | — | `200` {cargos_en_tarjeta, pendientes, en_revision} · `404` pagos no activos | Sí |
| POST | `/v2/pagos/procesar` | — | `200` {resumen, pendientes} · `404` · `422` | Sí, con `Idempotency-Key` |
| POST | `/v2/pagos/garantias` | {reserva, monto} | `200` {reserva, monto, garantia, transaccion} · `400` tipos inválidos o monto distinto del de la garantía · `404` · `409` la reserva no requiere garantía · `422` misma clave con otro monto | Sí, con `Idempotency-Key` |
| GET | `/v2/pagos/garantias/{id}` | — | `200` {reserva, estado, monto, transaccion, reembolsado} · `404` sin reserva o sin garantía | Sí |
| GET | `/v2/avisos` | — | `200` {pendientes, muertos} | Sí |
| POST | `/v2/avisos/procesar` | — | `200` {resumen, pendientes, muertos} · `422` | Sí, con `Idempotency-Key` |
| GET | `/v2/cache/estadisticas` | — | `200` {consultas, aciertos, fallos, entradas} · `404` caché no activa | Sí |
| GET | `/v2/salud` | — | `200` {estado: "ok"} | Sí |

**Infraestructura**

| Método |          Ruta         | Cuerpo |                 Respuestas posibles                  | Idempotente |
|--------|-----------------------|--------|------------------------------------------------------|-------------|
|  GET   | `/balanceador/estado` |   —    | `200` {v1: {instancia: sana}, v2: {instancia: sana}} |      Sí     |

**Qué cambio obligó a crear /v2/**

Las **salas de estudio**. Se reservan en bloques de 30, 60 o 90 minutos y pueden empezar a la media hora. El contrato de `/v1/` solo tiene `"hora": 18`, un entero, así que no puede expresar una reserva que empieza a las 18:30 ni una que dura 90 minutos. La app nueva necesita enviar `"inicio": "18:30"` y `"duracion_min": 90`, y recibir `inicio`, `duracion_min` y `fin` en las respuestas.

Cambiar el formato de `/v1/` habría roto la app vieja: lo que antes era válido (`hora`) pasaría a ser inválido, y las respuestas cambiarían de forma. Como la mitad de los estudiantes no va a actualizar la app este semestre (RNF-16), ese cambio solo podía ir en una versión nueva. Por eso `/v1/` quedó congelada y las dos versiones trabajan sobre las mismas reservas: cada una lee las reservas de la otra en su propio formato (escenario 9).

Los demás agregados (idempotencia, lista de espera, búsqueda por niveles, finanzas y pagos) no rompen nada, pero también se publicaron solo en `/v2/` para no modificar el contrato que usa la app vieja.

**Rutas equivalentes a las del enunciado**

El enunciado pide que `POST /v2/reservas` y `POST /v2/pagos` acepten la cabecera `Idempotency-Key`. En ReservaU las reservas se crean sobre el espacio que se reserva, así que esas rutas equivalen a:

| Ruta del enunciado  |                                         Ruta en ReservaU                                             |
|---------------------|------------------------------------------------------------------------------------------------------|
| `POST /v2/reservas` | `POST /v2/canchas/{id}/reservas`, `POST /v2/salas/{id}/reservas` y `POST /v2/recursos/{id}/reservas` |
|   `POST /v2/pagos`  |                                    `POST /v2/pagos/garantias`                                        |

Las cuatro aceptan `Idempotency-Key`: con la misma clave y el mismo cuerpo devuelven la respuesta guardada, y con la misma clave y otro cuerpo responden `422`. Además, la idempotencia se aplica a todos los POST y DELETE de `/v2/`, no solo a esas rutas. Los escenarios 7 y 10 de la simulación lo prueban.

## 2. Tabla de decisiones

| Decisión | Requerimiento que la justifica | Alternativa que descartaste | Qué se rompe sin ella | Clases y métodos |
|----------|--------------------------------|-----------------------------|-----------------------|------------------|
| **Arquitectura hexagonal** | RNF-6 (los clientes entran solo por la API), RNF-17 (cambiar de base de datos o de proveedor de mensajes sin tocar las reglas) | Capas tradicionales, donde la lógica llama directamente a SQLite y a los notificadores | Migrar a una base de datos o cambiar el proveedor de SMS obligaría a modificar el dominio y los casos de uso. Tampoco se podría correr la misma simulación con memoria y con SQLite y obtener la misma salida (escenario 11). | Puertos: `RepositorioReservas`, `RepositorioGarantias`, `Reloj`, `Notificador`, `PasarelaPagos`. Adaptadores: `RepositorioReservasMemoria`, `RepositorioReservasSQLite`, `RepositorioGarantiasMemoria`, `RelojSimulado`, `NotificadorNorte`, `NotificadorSur`, `PasarelaSimulada`. Armado: `configuracion.crear_fachada()`, `crear_repositorio()` |
| **Agregado Cancha** | RF-4 (no hay reservas solapadas), RF-28 (cancha completa todo o nada), RNF-13 (la confirmación se decide con el estado de la cancha) | Verificar la disponibilidad en el caso de uso consultando el repositorio | Dos solicitudes simultáneas podrían ver la franja libre y confirmarse las dos. Una reserva de cancha completa podría pasar con una mitad ocupada. | `Cancha.agregar_reserva()`, `verificar_disponibilidad()`, `hay_bloqueo()`, `_libre()`, `CanchaDivisible.libre_completo()`, `MitadCancha._libre()`, `ReservaFacade.reservar_cancha()` (dentro de `candado`) |
| **Agregado Recurso** | RF-31 (máximo 2 reservas por recurso y día), RNF-8 (estudiante con 3 reservas) | Contar las reservas del estudiante en el caso de uso antes de reservar | Es el incidente del primer lunes: dos teléfonos cuentan "1 reserva" al mismo tiempo y los dos registran, así que el estudiante termina con 3. | `Recurso.reservar()` (con `_candado`), `reservas_activas_de()`, `cancelar()`, `LimiteDiario.permite()`, `ReservaRecurso` (inmutable), `Equipo.reservar()` |
| **Agregado Sala** | RF-30 (bloques de 30, 60 o 90 min que empiezan a las :00 o :30), RF-4 | Validar los bloques solo en la API | Una reserva creada por otra vía podría tener una duración inválida o solaparse con otra. | `Sala.reservar()` (con `_candado`), `disponible()`, `cancelar()`, `ReservaRecurso` |
| **Agregado Usuario** | RF-15 y RF-16 (3 no-shows en el mes suspenden 7 días) | Calcular la suspensión en la fachada en cada reserva | La regla quedaría repartida en varios casos de uso y alguno podría olvidarla. | `Usuario.registrar_veto()`, `contar_vetos_mensuales()`, `esta_suspendido()`, `cancelar_reserva()` |
| **Agregado ListaEspera** | RF-32 a RF-35 (fila por orden de llegada, oferta de 15 min, cierre y aceptación) | Guardar las ofertas como filas sueltas y revisarlas desde la API | Podría haber dos ofertas vigentes para la misma franja, o una oferta vencida que todavía se puede aceptar. | `ListaEsperaConPlazo.anotar()`, `aceptar()`, `revisar_vencimientos()`, `_ofrecer_siguiente()`, `Oferta` (inmutable) |
| **Agregado Garantia** (contexto Pagos) | RF-36 y RF-37 (cobrar, reembolsar o retener), RF-38 (Reservas no modifica Pagos) | Que `Reserva` guarde la garantía y la fachada cambie su estado | Reservas escribiría en los registros de Finanzas, y un error de Pagos podría dejar una reserva a medio cancelar. Además, Pagos dependería de las clases de Reservas. | `Garantia.registrar_pago()`, `resolver()`, `registrar_reembolso()`, `RepositorioGarantias.obtener(id_reserva)`, `TrabajadorCobros._cobrar()`, `_resolver()` |
| **Composite** | RF-26 y RF-27 (búsqueda a cualquier nivel), RNF-15 (agregar alas sin reescribir la búsqueda) | Un `if` por tipo de espacio en la búsqueda (campus, edificio, piso…) | Agregar el nivel "ala" obligaría a modificar la búsqueda. Cada nivel tendría su propia función, con resultados posiblemente distintos. | `ComponenteEspacio.buscar_libres()`, `disponible()`, `libre_completo()`, `EspacioCompuesto.agregar()`, `hijos()`, `Campus`, `Edificio`, `Piso`, `Sala`, `Cancha`, `Equipo` |
| **Observer** | RNF-14 (el calendario avisa después del cambio y no conoce a sus observadores), RF-33 (ofrecer la franja liberada), RNF-12 (invalidar la caché) | Que la fachada llame directamente a la caché y a la lista de espera | El calendario quedaría acoplado a cada interesado, y agregar un observador nuevo obligaría a modificarlo. Sin el aviso, nadie se entera de que una franja se liberó. | `Calendario.suscribir()`, `publicar()`, `ReservaFacade._publicar()`, `CacheDisponibilidad._al_cambiar()`, `ListaEsperaConPlazo._al_liberarse()`, `_al_ocuparse()` |
| **Caché** | RNF-3 (50 consultas, 1 al repositorio), RNF-12 (máximo 20 s de antigüedad), RNF-13 (la caché nunca decide una reserva) | Consultar siempre el repositorio, o usar solo tiempo de vida sin invalidar | Sin caché, las 240,000 consultas de la hora pico van todas a la base de datos. Sin invalidación, durante 20 s se vería libre una franja ya ocupada. | `CacheDisponibilidad.disponible()`, `invalidar_fecha()`, `estadisticas()`, `ReservaFacade.consultar_disponibilidad()` |
| **Colas** (notificaciones y cobros) | RNF-11 (caída del proveedor de mensajes), RF-38 (Reservas le comunica a Pagos por una cola), RNF-7 | Enviar el aviso y cobrar dentro de la misma operación de reservar | Es el incidente del proveedor de Campus Sur: la reserva queda registrada, pero la app devuelve error y el estudiante reintenta y recibe "hora ocupada". Además, una respuesta perdida de la pasarela dejaría la reserva en duda. | `ColaNotificaciones`, `TrabajadorNotificaciones.procesar_uno()`, `ColaRevision`, `NotificadorEncolado`, `ColaCobros.encolar_cobro()`, `encolar_resultado()`, `TrabajadorCobros.procesar_uno()` |
| **Idempotencia** | RNF-7 (triple cobro), RNF-10 (reintento seguro tras una caída), RNF-11 (reintento del estudiante) | Detectar duplicados comparando el usuario, el monto y la hora | Es el incidente del triple cobro: la respuesta se pierde, la app reintenta y la tarjeta queda con 3 cargos. Además, el balanceador no podría reenviar un POST a otra instancia sin riesgo. | `ApiReservasV2.manejar()`, `_diferencia()`, `AlmacenIdempotencia`, `SolicitudCobro.clave_idempotencia()`, `PasarelaSimulada.cobrar(clave)` |
| **Versionado** | RF-41 y RF-42 (/v1/ y /v2/ sobre las mismas reservas), RNF-16 (la app vieja sigue funcionando) | Cambiar el formato de `/v1/` para aceptar `inicio` y `duracion_min` | La mitad de los estudiantes, que no actualiza la app, dejaría de poder reservar. | `EnrutadorVersiones.manejar()`, `ApiReservas`, `ApiReservasV2._reservar_sala()`, `_franja_sala()`, `_franja_json()`, `_rechazar_hora()` |
| **Balanceo** (round robin con health checks) | RNF-9 (servidor caído a las 7:12), RNF-10 | Un solo servidor, o hash por IP | Es el incidente de las 7:12: si se cae el único servidor, ReservaU queda 40 minutos fuera de servicio. Con hash por IP, la NAT del campus mandaría a casi todos a una sola instancia. | `BalanceadorCarga.manejar()`, `_siguiente_sana()`, `revisar_salud()`, `revisar_si_toca()`, `_marcar_caida()`, `_es_seguro_reintentar()` |
| **Clave de partición** (`id_sede`) | RNF-4 (sedes nuevas sin rediseño), RNF-19 | Particionar por `id_estudiante` o por un hash de `id_recurso` | Con `id_estudiante`, la consulta más frecuente (disponibilidad) queda en scatter-gather, y el solapamiento ya no se puede verificar en una sola transacción. Con un hash de `id_recurso`, el reporte por sede consulta todos los shards y sumar sedes obliga a mover datos. | No se implementa (se justifica en la sección 1.3). El punto de extensión es el puerto `RepositorioReservas`, que se elige en `crear_repositorio()`. |
| **Réplicas** | RNF-13 (la verificación lee la primaria), RNF-12, consistencia "leer lo que escribí" | Leer todo de la primaria, o leer todo de las réplicas | Si todo va a la primaria, esta se satura en el minuto pico. Si la verificación lee una réplica atrasada, puede haber doble reserva. Sin la marca de escritura, el estudiante no ve su propia reserva al instante. | No se implementa (se justifica en la sección 1.4). El punto de extensión es el puerto `RepositorioReservas`. |

## 3. Qué le pasó al Facade del PSet 2

En el PSet 2, `ReservaFacade` era la puerta de entrada del sistema: los clientes (la simulación) la llamaban directamente con cuatro operaciones (reservar, reservar de forma recurrente, cancelar y bloquear). La fachada creaba sus propias dependencias y enviaba las notificaciones directamente.

En el PSet 3 la fachada sigue existiendo, pero cambió de papel:

- **Pasó a ser el puerto de entrada de los casos de uso.** Vive en `casos_de_uso/` y ya no la llama ningún cliente: la llaman los adaptadores de entrada (`ApiReservas` y `ApiReservasV2`). La simulación solo envía solicitudes HTTP simuladas al balanceador, así que nunca toca la fachada.
- **Ya no crea sus dependencias, las recibe.** El repositorio, la caché, las colas, la pasarela y el calendario le llegan por el constructor desde `configuracion.py`. Si falta el repositorio, lanza un error. Por eso se puede cambiar de memoria a SQLite, o de proveedor de mensajes, sin tocarla.
- **Ya no habla directamente con el exterior.** Los avisos al estudiante entran a la cola de notificaciones a través de `NotificadorEncolado`, y los cobros y resultados de garantía entran a la cola de cobros. La fachada nunca escribe en la garantía: solo encola el `idReserva` con el resultado, y Pagos resuelve el resto.
- **Publica eventos en lugar de llamar a cada interesado.** Después de cada cambio de estado publica "ocupada" o "liberada" en el `Calendario`, y la caché y la lista de espera reaccionan por su cuenta (Observer).
- **Tiene más operaciones.** Además de las cuatro del PSet 2, ofrece consultar disponibilidad (a través de la caché), cancelar reservas de sala, consultar resultados para Finanzas y procesar avisos y pagos.
- **Conserva el candado.** La sección crítica de escritura (verificar y registrar) sigue protegida con `threading.Lock`, como en el PSet 2.

En resumen: el Facade dejó de ser la cara del sistema hacia los clientes (ahora ese papel lo tiene la API REST) y pasó a coordinar los casos de uso en el centro del hexágono, dependiendo solo del dominio y de los puertos.