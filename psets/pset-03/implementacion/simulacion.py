import io
import json
from contextlib import redirect_stdout
from datetime import datetime
from types import SimpleNamespace

from adaptadores.api_rest import ApiReservas
from adaptadores.api_rest_v2 import AlmacenIdempotencia, ApiReservasV2
from adaptadores.balanceador import BalanceadorCarga
from adaptadores.enrutador_versiones import EnrutadorVersiones
from adaptadores.pasarela_simulada import PasarelaSimulada
from adaptadores.reloj_simulado import RelojSimulado
from casos_de_uso.cache_disponibilidad import CacheDisponibilidad
from casos_de_uso.cola_cobros import ColaCobros
from casos_de_uso.cola_notificaciones import ColaNotificaciones, ColaRevision
from casos_de_uso.lista_espera import ListaEsperaConPlazo
from casos_de_uso.trabajador_cobros import TrabajadorCobros
from casos_de_uso.trabajador_notificaciones import TrabajadorNotificaciones
from configuracion import crear_fachada, crear_repositorio, crear_repositorio_garantias, crear_sede_norte, crear_sede_sur
from dominio.calendario import Calendario
from dominio.espacios import Campus, Edificio, Equipo, Piso, Sala
from dominio.recurso import Recurso
from dominio.cancha import Cancha, CanchaDivisible
from dominio.usuarios import Estudiante

FECHA = "2026-10-14"


def armar_sistema(con_pagos=False, base_de_datos="memoria"):
    reloj = RelojSimulado(datetime(2026, 10, 10, 9, 0))
    calendario = Calendario()
    cola_avisos, avisos_muertos = ColaNotificaciones(), ColaRevision()
    pagos = {}
    garantias = None
    if con_pagos:
        cola_cobros, cobros_en_revision = ColaCobros(), ColaRevision()
        garantias = crear_repositorio_garantias()
        pagos = {"pasarela": PasarelaSimulada(), "cola_cobros": cola_cobros, "revision_cobros": cobros_en_revision,
                 "trabajador_cobros": TrabajadorCobros(cola_cobros, cobros_en_revision, cola_avisos, garantias)}
    fachada = crear_fachada(calendario=calendario, cache=CacheDisponibilidad(calendario, reloj),
                            repositorio=crear_repositorio(base_de_datos),
                            cola_avisos=cola_avisos, revision_avisos=avisos_muertos,
                            trabajador_avisos=TrabajadorNotificaciones(cola_avisos, avisos_muertos), **pagos)

    sede_norte = crear_sede_norte(cola_avisos)
    sede_sur = crear_sede_sur(cola_avisos)
    cancha_sur = Cancha("Disponible", "Fútbol", "Cancha Sur 1", sede_sur)
    campus = Campus("Campus Norte")
    cancha = campus.agregar(CanchaDivisible("Disponible", "Fútbol", "Cancha Principal", sede_norte))
    biblioteca = campus.agregar(Edificio("Biblioteca"))
    piso_1 = biblioteca.agregar(Piso("Piso 1"))
    piso_2 = biblioteca.agregar(Piso("Piso 2"))
    sala_101 = piso_1.agregar(Sala("Sala 101"))
    sala_102 = piso_1.agregar(Sala("Sala 102"))
    sala_201 = piso_2.agregar(Sala("Sala 201"))
    proyector = sala_101.agregar(Equipo(Recurso(1, "Proyector", "General")))

    usuarios = {
        1: Estudiante("Ana", "pw", 1, "E001", "ana@uni.edu"),
        2: Estudiante("Luis", "pw", 2, "E002", "luis@uni.edu"),
        3: Estudiante("Marta", "pw", 3, "E003", "marta@uni.edu"),
    }
    canchas = {1: cancha, 2: cancha.norte, 3: cancha.sur, 4: cancha_sur}
    salas = {1: sala_101, 2: sala_102, 3: sala_201}
    recursos = {1: proyector}
    espacios = {1: campus, 2: biblioteca, 3: piso_1, 4: piso_2, 5: sala_101, 6: sala_102, 7: sala_201, 8: cancha}

    balanceador_v1 = BalanceadorCarga(ruta_salud="/salud", reloj=reloj)
    balanceador_v2 = BalanceadorCarga(ruta_salud="/v2/salud", reloj=reloj)
    claves = AlmacenIdempotencia()
    lista_espera = ListaEsperaConPlazo(calendario, reloj, fachada.reservar_cancha)
    instancias = {}
    for nombre in ("A", "B", "C"):
        instancias[f"v1-{nombre}"] = ApiReservas(fachada, reloj, usuarios, canchas, salas, recursos)
        instancias[f"v2-{nombre}"] = ApiReservasV2(fachada, reloj, usuarios, canchas, salas, recursos,
                                                   almacen_claves=claves, espacios=espacios, lista_espera=lista_espera,
                                                   repositorio_garantias=garantias)
        balanceador_v1.conectar(instancias[f"v1-{nombre}"], f"v1-{nombre}")
        balanceador_v2.conectar(instancias[f"v2-{nombre}"], f"v2-{nombre}")

    entorno = SimpleNamespace(reloj=reloj, proveedor_sur=sede_sur.notificador, pasarela=pagos.get("pasarela"),
                              instancias=instancias)
    return EnrutadorVersiones(balanceador_v1, balanceador_v2), entorno


def enviar(puerta, metodo, ruta, cuerpo=None, cabeceras=None):
    linea = f"entrada>> {metodo} {ruta}"
    if cuerpo:
        linea += f"  {json.dumps(cuerpo, ensure_ascii=False)}"
    if cabeceras:
        linea += f"  {cabeceras}"
    print(linea)
    codigo, respuesta = puerta.manejar(metodo, ruta, cuerpo, cabeceras)
    print(f"salida<< {codigo} {json.dumps(respuesta, ensure_ascii=False)}")
    return codigo, respuesta


def titulo(texto):
    print()
    print()
    print("=" * 10 + texto + "=" * 10)


def escenario_busqueda_por_niveles():
    titulo("Misma búsqueda de 18:00 a 19:00 en campus, biblioteca, piso y sala")
    puerta, _ = armar_sistema()

    print("\n1. Ana (app nueva, v2) reserva la Sala 101 de 18:00 a 19:00------------")
    enviar(puerta, "POST", "/v2/salas/1/reservas",
           {"usuario": 1, "fecha": FECHA, "inicio": "18:00", "duracion_min": 60},
           {"Idempotency-Key": "ana-sala-101"})

    print("\n2. Luis (app vieja, v1) reserva la mitad norte de la Cancha Principal a las 18-----------")
    enviar(puerta, "POST", "/canchas/2/reservas", {"usuario": 2, "fecha": FECHA, "hora": 18})

    busquedas = [(1, "el campus"), (2, "la biblioteca"), (3, "el Piso 1"), (5, "la Sala 101")]
    for paso, (id_espacio, nombre) in enumerate(busquedas, start=3):
        print(f"\n{paso}. ¿Qué hay libre el {FECHA} de 18:00 a 19:00 en {nombre}?---------------")
        codigo, respuesta = enviar(puerta, "GET", f"/v2/espacios/{id_espacio}/libres?fecha={FECHA}&desde=18:00&hasta=19:00")
        if codigo == 200:
            print(f"   Libres en {respuesta['espacio']}: {len(respuesta['libres'])}")
            for libre in respuesta["libres"]:
                print(f"   - {libre['ruta']} ({libre['tipo']})")


def escenario_media_cancha_bloquea_completa():
    titulo("Reserva de media cancha y rechazo de la cancha completa sin cambiar nada")
    puerta, _ = armar_sistema()

    print("\n1. Ana (app vieja, v1) reserva la mitad norte de la Cancha Principal a las 16------------")
    enviar(puerta, "POST", "/canchas/2/reservas", {"usuario": 1, "fecha": FECHA, "hora": 16})

    print("\n2. Antes del intento: ¿qué hay libre en la Cancha Principal de 16:00 a 17:00?------------")
    enviar(puerta, "GET", f"/v2/espacios/8/libres?fecha={FECHA}&desde=16:00&hasta=17:00")

    print("\n3. Luis (app vieja, v1) intenta reservar la Cancha Principal completa a las 16------------")
    enviar(puerta, "POST", "/canchas/1/reservas", {"usuario": 2, "fecha": FECHA, "hora": 16})

    print("\n4. Después del intento: ¿qué hay libre en la Cancha Principal de 16:00 a 17:00?------------")
    enviar(puerta, "GET", f"/v2/espacios/8/libres?fecha={FECHA}&desde=16:00&hasta=17:00")

    print("\n5. La mitad sur sigue disponible y la mitad norte sigue ocupada----------------")
    enviar(puerta, "GET", f"/canchas/3/disponibilidad?fecha={FECHA}&hora=16")
    enviar(puerta, "GET", f"/canchas/2/disponibilidad?fecha={FECHA}&hora=16")

    print("\n6. Registro de reservas (Finanzas): solo existe la reserva de Ana----------------")
    enviar(puerta, "GET", "/v2/finanzas/reservas")


def escenario_tercera_reserva_recurso():
    titulo("Tercera reserva del mismo recurso el mismo día rechazada por el agregado")
    puerta, _ = armar_sistema()
    pasos_tercera_reserva_recurso(puerta)


def pasos_tercera_reserva_recurso(puerta):
    print("\n1. Ana (app vieja, v1) reserva el Proyector a las 9------------")
    enviar(puerta, "POST", "/recursos/1/reservas", {"usuario": 1, "fecha": FECHA, "hora": 9})

    print("\n2. Ana reserva el Proyector a las 11 (segunda del día)------------")
    enviar(puerta, "POST", "/recursos/1/reservas", {"usuario": 1, "fecha": FECHA, "hora": 11})

    print("\n3. Ana intenta una tercera reserva del Proyector a las 15------------")
    enviar(puerta, "POST", "/recursos/1/reservas", {"usuario": 1, "fecha": FECHA, "hora": 15})

    print("\n4. El rechazo no cambió nada: el Proyector sigue libre a las 15------------")
    enviar(puerta, "GET", f"/recursos/1/disponibilidad?fecha={FECHA}&hora=15")

    print("\n5. Luis (otro estudiante) sí puede reservar el Proyector a las 15------------")
    enviar(puerta, "POST", "/recursos/1/reservas", {"usuario": 2, "fecha": FECHA, "hora": 15})


def escenario_lista_espera_vence_y_acepta_segundo():
    titulo("Cancelación con dos en lista de espera: la primera oferta vence y el segundo acepta")
    puerta, entorno = armar_sistema()
    reloj = entorno.reloj
    ruta_espera = f"/v2/canchas/1/espera?fecha={FECHA}&hora=18"

    print("\n1. Marta (app vieja, v1) reserva la Cancha Principal completa a las 18------------")
    _, reserva = enviar(puerta, "POST", "/canchas/1/reservas", {"usuario": 3, "fecha": FECHA, "hora": 18})

    print("\n2. Ana (app nueva, v2) se anota en la lista de espera de esa franja------------")
    enviar(puerta, "POST", "/v2/canchas/1/espera", {"usuario": 1, "fecha": FECHA, "hora": 18})

    print("\n3. Luis (app nueva, v2) se anota después de Ana------------")
    enviar(puerta, "POST", "/v2/canchas/1/espera", {"usuario": 2, "fecha": FECHA, "hora": 18})

    print(f"\n4. Marta cancela su reserva a tiempo ({reloj.ahora():%Y-%m-%d %H:%M}): la franja se libera y se ofrece a Ana------------")
    enviar(puerta, "DELETE", f"/reservas/{reserva['id']}", {"usuario": 3})

    print("\n5. Estado de la lista: Ana tiene la oferta, Luis espera------------")
    enviar(puerta, "GET", ruta_espera)

    reloj.avanzar(minutos=16)
    print(f"\n6. Pasan 16 minutos simulados ({reloj.ahora():%H:%M}) y Ana no aceptó------------")

    print("\n7. Luis consulta la lista: la oferta de Ana vence y pasa a Luis------------")
    enviar(puerta, "GET", ruta_espera)

    print("\n8. Ana intenta aceptar tarde------------")
    enviar(puerta, "POST", "/v2/canchas/1/espera/aceptar", {"usuario": 1, "fecha": FECHA, "hora": 18})

    print("\n9. Luis acepta su oferta a tiempo (no recibe 'ya no está disponible')------------")
    enviar(puerta, "POST", "/v2/canchas/1/espera/aceptar", {"usuario": 2, "fecha": FECHA, "hora": 18})

    print("\n10. Estado final de la lista: sin fila ni oferta------------")
    enviar(puerta, "GET", ruta_espera)


def escenario_cache_disponibilidad():
    titulo("50 consultas iguales con caché, reserva que la invalida y consulta actualizada")
    puerta, _ = armar_sistema()
    ruta = f"/canchas/3/disponibilidad?fecha={FECHA}&hora=18"

    print("\n1. 50 consultas iguales: ¿está libre la mitad sur de la Cancha Principal a las 18?------------")
    print("Consulta 1:")
    enviar(puerta, "GET", ruta)
    resultados = [puerta.manejar("GET", ruta)[1]["disponible"] for _ in range(48)]
    print(f"... 48 consultas iguales (todas disponible: {json.dumps(all(resultados))})")
    print("Consulta 50:")
    enviar(puerta, "GET", ruta)

    print("\n2. ¿Cuántas llegaron al repositorio? (fallos = fueron a la fuente real)------------")
    _, estadisticas = enviar(puerta, "GET", "/v2/cache/estadisticas")
    print(f"   De {estadisticas['consultas']} consultas, {estadisticas['fallos']} llegó al repositorio "
          f"y {estadisticas['aciertos']} las respondió la caché")

    print("\n3. Luis (app vieja, v1) reserva la mitad sur a las 18: la caché se invalida------------")
    enviar(puerta, "POST", "/canchas/3/reservas", {"usuario": 2, "fecha": FECHA, "hora": 18})

    print("\n4. La misma consulta ya devuelve el dato actualizado------------")
    enviar(puerta, "GET", ruta)

    print("\n5. Estadísticas: la consulta después de la reserva fue de nuevo al repositorio------------")
    enviar(puerta, "GET", "/v2/cache/estadisticas")


def escenario_proveedor_sur_caido():
    titulo("Proveedor de mensajes de Campus Sur caído: aviso en cola, entrega y mensaje muerto")
    puerta, entorno = armar_sistema()
    proveedor = entorno.proveedor_sur

    proveedor.disponible = False
    print("\n1. Se cae el proveedor de mensajes de texto de Campus Sur------------")

    print("\n2. Ana (app vieja, v1) reserva la Cancha Sur 1 a las 10: se confirma aunque el proveedor esté caído------------")
    enviar(puerta, "POST", "/canchas/4/reservas", {"usuario": 1, "fecha": FECHA, "hora": 10})

    print("\n3. El aviso de Ana espera en la cola (1 intento fallido)------------")
    enviar(puerta, "GET", "/v2/avisos")

    proveedor.disponible = True
    print("\n4. El proveedor de Campus Sur vuelve------------")

    print("\n5. El trabajador procesa la cola: el aviso de Ana se entrega------------")
    enviar(puerta, "POST", "/v2/avisos/procesar")

    proveedor.disponible = False
    print("\n6. El proveedor de Campus Sur se cae otra vez------------")

    print("\n7. Luis (app vieja, v1) reserva la Cancha Sur 1 a las 11: se confirma (intento 1 del aviso)------------")
    enviar(puerta, "POST", "/canchas/4/reservas", {"usuario": 2, "fecha": FECHA, "hora": 11})

    print("\n8. El trabajador reintenta el aviso de Luis (intento 2)------------")
    enviar(puerta, "POST", "/v2/avisos/procesar")

    print("\n9. El trabajador reintenta el aviso de Luis (intento 3): pasa a la cola de mensajes muertos------------")
    enviar(puerta, "POST", "/v2/avisos/procesar")

    print("\n10. Estado final: nada pendiente y el aviso de Luis guardado en mensajes muertos------------")
    enviar(puerta, "GET", "/v2/avisos")


def escenario_cobro_con_respuesta_perdida():
    titulo("Cobro de garantía con la respuesta perdida dos veces: un solo cargo y 422 con otro monto")
    puerta, entorno = armar_sistema(con_pagos=True)

    entorno.pasarela.perder_respuestas = 2
    print("\n1. La red entre la API y la pasarela perderá las próximas 2 respuestas------------")

    print("\n2. Ana (app nueva, v2) reserva la Cancha Principal a las 18: se cobra la garantía y la respuesta se pierde (intento 1)------------")
    _, reserva = enviar(puerta, "POST", "/v2/canchas/1/reservas", {"usuario": 1, "fecha": FECHA, "hora": 18},
                        {"Idempotency-Key": "ana-cancha-18"})

    print("\n3. Estado de pagos: la tarjeta ya tiene el cargo, pero el cobro sigue en la cola------------")
    enviar(puerta, "GET", "/v2/pagos")

    print("\n4. El trabajador reintenta con la misma clave de idempotencia: la respuesta se pierde otra vez (intento 2)------------")
    enviar(puerta, "POST", "/v2/pagos/procesar")

    print("\n5. El trabajador reintenta (intento 3): ahora sí llega la respuesta------------")
    enviar(puerta, "POST", "/v2/pagos/procesar")

    print("\n6. La tarjeta quedó con un único cargo y la cola de cobros está vacía------------")
    enviar(puerta, "GET", "/v2/pagos")

    print("\n7. La app de Ana confirma el pago de su garantía con la clave 'garantia-ana-1'------------")
    enviar(puerta, "POST", "/v2/pagos/garantias", {"reserva": reserva["id"], "monto": 5},
           {"Idempotency-Key": "garantia-ana-1"})

    print("\n8. La misma clave con otro monto es rechazada con 422------------")
    enviar(puerta, "POST", "/v2/pagos/garantias", {"reserva": reserva["id"], "monto": 7},
           {"Idempotency-Key": "garantia-ana-1"})

    print("\n9. La tarjeta sigue con un único cargo------------")
    enviar(puerta, "GET", "/v2/pagos")


def escenario_reembolso_y_retencion_por_cola():
    titulo("Cancelación a tiempo con reembolso y no-show con retención, ambos por la cola de Pagos")
    puerta, entorno = armar_sistema(con_pagos=True)
    reloj = entorno.reloj

    print("\n1. Ana (app nueva, v2) reserva la mitad norte a las 18: se cobra su garantía------------")
    _, reserva_ana = enviar(puerta, "POST", "/v2/canchas/2/reservas", {"usuario": 1, "fecha": FECHA, "hora": 18},
                            {"Idempotency-Key": "ana-norte-18"})

    print("\n2. Luis (app nueva, v2) reserva la mitad sur a las 18: se cobra su garantía------------")
    _, reserva_luis = enviar(puerta, "POST", "/v2/canchas/3/reservas", {"usuario": 2, "fecha": FECHA, "hora": 18},
                             {"Idempotency-Key": "luis-sur-18"})

    print("\n3. Pagos: dos cargos de $5 en la tarjeta------------")
    enviar(puerta, "GET", "/v2/pagos")

    print(f"\n4. Ana cancela a tiempo ({reloj.ahora():%Y-%m-%d %H:%M}): el reembolso viaja por la cola de Pagos------------")
    enviar(puerta, "DELETE", f"/v2/reservas/{reserva_ana['id']}", {"usuario": 1},
           {"Idempotency-Key": "ana-cancela-norte"})

    print("\n5. Garantía de Ana: reembolsada por completo------------")
    enviar(puerta, "GET", f"/v2/pagos/garantias/{reserva_ana['id']}")

    reloj.fijar(datetime(2026, 10, 14, 17, 0))
    print(f"\n6. Llega el día de la reserva ({reloj.ahora():%Y-%m-%d %H:%M}), una hora antes de las 18------------")

    print("\n7. Luis cancela tarde: es no-show y la retención viaja por la cola de Pagos------------")
    enviar(puerta, "DELETE", f"/v2/reservas/{reserva_luis['id']}", {"usuario": 2},
           {"Idempotency-Key": "luis-cancela-sur"})

    print("\n8. Garantía de Luis: retenida------------")
    enviar(puerta, "GET", f"/v2/pagos/garantias/{reserva_luis['id']}")

    print("\n9. Pagos: el cargo de Ana figura reembolsado, el de Luis se queda y la cola está vacía------------")
    enviar(puerta, "GET", "/v2/pagos")


def escenario_versiones_leen_reservas_de_la_otra():
    titulo("App vieja (/v1/) y app nueva (/v2/): cada una lee la reserva de la otra en su formato")
    puerta, _ = armar_sistema()

    print("\n1. Ana (app vieja, /v1/) reserva la Sala 102 a las 16------------")
    enviar(puerta, "POST", "/v1/salas/2/reservas", {"usuario": 1, "fecha": FECHA, "hora": 16})

    print("\n2. Luis (app nueva, /v2/) reserva la Sala 102 de 18:30 por 90 minutos------------")
    enviar(puerta, "POST", "/v2/salas/2/reservas",
           {"usuario": 2, "fecha": FECHA, "inicio": "18:30", "duracion_min": 90},
           {"Idempotency-Key": "luis-sala-102"})

    print("\n3. La app vieja lee las reservas de la Sala 102 en su formato (\"hora\" entera)------------")
    enviar(puerta, "GET", "/v1/salas/2/reservas")

    print("\n4. La app nueva lee las reservas de la Sala 102 en su formato (\"inicio\" y \"duracion_min\")------------")
    enviar(puerta, "GET", "/v2/salas/2/reservas")


def escenario_instancia_caida_durante_reintento_de_cobro():
    titulo("Instancia caída mientras se reintenta un cobro: el reintento va a otra instancia y no cobra dos veces")
    puerta, entorno = armar_sistema(con_pagos=True)

    entorno.pasarela.perder_respuestas = 1
    print("\n1. La red entre la API y la pasarela perderá la próxima respuesta------------")

    print("\n2. Ana (app nueva, v2) reserva la Cancha Principal a las 18 (atiende v2-A): se cobra la garantía y la respuesta se pierde------------")
    enviar(puerta, "POST", "/v2/canchas/1/reservas", {"usuario": 1, "fecha": FECHA, "hora": 18},
           {"Idempotency-Key": "ana-cancha-18"})

    print("\n3. Pagos (atiende v2-B): la tarjeta ya tiene el cargo tx-1 y el cobro sigue pendiente en la cola------------")
    enviar(puerta, "GET", "/v2/pagos")

    entorno.instancias["v2-C"].caida = True
    print("\n4. Se cae la instancia v2-C------------")

    print("\n5. Se reintenta el cobro: le toca a v2-C, que está caída; el balanceador lo reenvía a v2-A------------")
    enviar(puerta, "POST", "/v2/pagos/procesar", cabeceras={"Idempotency-Key": "reintento-cobro-ana"})

    print("\n6. Estado del balanceador: v2-C fuera del reparto------------")
    enviar(puerta, "GET", "/balanceador/estado")

    print("\n7. Pagos: la tarjeta sigue con un único cargo y la cola de cobros está vacía------------")
    enviar(puerta, "GET", "/v2/pagos")


def corrida_con_repositorio(base_de_datos):
    puerta, _ = armar_sistema(base_de_datos=base_de_datos)
    pasos_tercera_reserva_recurso(puerta)

    print("\n6. Ana (app vieja, v1) reserva la mitad norte a las 18: se guarda en el repositorio------------")
    enviar(puerta, "POST", "/canchas/2/reservas", {"usuario": 1, "fecha": FECHA, "hora": 18})

    print("\n7. Finanzas lee las reservas desde el repositorio------------")
    enviar(puerta, "GET", "/v2/finanzas/reservas")


def escenario_repositorio_memoria_y_sqlite():
    titulo("Escenario 3 con repositorio en memoria y con SQLite: misma salida")
    salidas = {}
    for base_de_datos in ("memoria", "sqlite"):
        print(f"\n>>> Corrida con repositorio: {base_de_datos}")
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            corrida_con_repositorio(base_de_datos)
        salidas[base_de_datos] = buffer.getvalue()
        print(salidas[base_de_datos], end="")

    print(f"\nSalidas idénticas: {json.dumps(salidas['memoria'] == salidas['sqlite'])}")


if __name__ == "__main__":
    escenario_busqueda_por_niveles()
    escenario_media_cancha_bloquea_completa()
    escenario_tercera_reserva_recurso()
    escenario_lista_espera_vence_y_acepta_segundo()
    escenario_cache_disponibilidad()
    escenario_proveedor_sur_caido()
    escenario_cobro_con_respuesta_perdida()
    escenario_reembolso_y_retencion_por_cola()
    escenario_versiones_leen_reservas_de_la_otra()
    escenario_instancia_caida_durante_reintento_de_cobro()
    escenario_repositorio_memoria_y_sqlite()
