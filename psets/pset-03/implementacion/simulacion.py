from datetime import datetime
from adaptadores.api_y_balanceador import BalanceadorCarga, ErrorInstanciaCaida, InstanciaAPI
from adaptadores.mensajeria_y_pagos import (
    ColaMensajesSimulada,
    PasarelaPagosSimulada,
    WorkerNotificaciones,
    WorkerPagos,
)
from adaptadores.reloj import RelojSimulado
from adaptadores.repositorios import (
    AlmacenIdempotenciaCompartido,
    CacheAsideDisponibilidad,
    RepositorioEnMemoria,
    RepositorioSQLite,
)
from adaptadores.sedes import EmailNorteNotificador, SMSSurNotificador, SedeNorteFactory, SedeSurFactory
from casos_de_uso.servicios import ServiciosReservaU
from dominio.entidades import Solicitante
from dominio.espacios import CanchaDivisible, ContenedorEspacio, RecursoReservable


def construir_entorno(usar_sqlite: bool = False):
    reloj = RelojSimulado(datetime(2026, 11, 16, 10, 0))

    # Árbol Composite: Campus Norte -> Biblioteca (Piso 2 -> Ala Norte -> Salas) y Complejo Deportivo (Cancha Principal divisible)
    campus_norte = ContenedorEspacio("campus_norte", "Campus Norte", "Norte", "Campus")
    biblioteca = ContenedorEspacio("bib_norte", "Biblioteca Central", "Norte", "Edificio")
    piso_2 = ContenedorEspacio("bib_p2", "Piso 2 Biblioteca", "Norte", "Piso")
    ala_norte = ContenedorEspacio("bib_p2_ala_n", "Ala Norte Piso 2", "Norte", "Ala")

    sala_1 = RecursoReservable("sala_201", "Sala Estudio 201", "Norte", "sala")
    sala_2 = RecursoReservable("sala_202", "Sala Estudio 202 (Proyector)", "Norte", "sala")
    proyector_1 = RecursoReservable("proy_01", "Proyector Portátil 01", "Norte", "equipo")

    ala_norte.agregar(sala_1).agregar(sala_2)
    piso_2.agregar(ala_norte).agregar(proyector_1)
    biblioteca.agregar(piso_2)

    complejo = ContenedorEspacio("comp_deportivo", "Complejo Deportivo", "Norte", "Edificio")
    mitad_a = RecursoReservable("cancha_prin_a", "Cancha Principal - Mitad A", "Norte", "media_cancha")
    mitad_b = RecursoReservable("cancha_prin_b", "Cancha Principal - Mitad B", "Norte", "media_cancha")
    cancha_principal = CanchaDivisible("cancha_prin", "Cancha Principal", "Norte", mitad_a, mitad_b)
    cancha_sur = RecursoReservable("cancha_sur_1", "Cancha Sur 1", "Sur", "cancha")
    balon_1 = RecursoReservable("balon_01", "Balón Oficial #1", "Norte", "equipo")

    complejo.agregar(cancha_principal).agregar(balon_1)
    campus_norte.agregar(biblioteca).agregar(complejo)

    campus_sur = ContenedorEspacio("campus_sur", "Campus Sur", "Sur", "Campus")
    campus_sur.agregar(cancha_sur)

    raiz = ContenedorEspacio("universidad", "ReservaU Global", "Norte", "Universidad")
    raiz.agregar(campus_norte).agregar(campus_sur)

    recursos_ids = ["sala_201", "sala_202", "proy_01", "cancha_prin_a", "cancha_prin_b", "cancha_sur_1", "balon_01"]

    email_norte = EmailNorteNotificador()
    sms_sur = SMSSurNotificador()
    sedes = {"Norte": SedeNorteFactory(email_norte), "Sur": SedeSurFactory(sms_sur)}

    repo = RepositorioSQLite(":memory:", recursos_ids) if usar_sqlite else RepositorioEnMemoria(recursos_ids)
    for sol in [
        Solicitante("ana", "Estudiante", "ana@usfq.edu.ec"),
        Solicitante("luis", "Estudiante", "luis@usfq.edu.ec"),
        Solicitante("sofia", "Estudiante", "sofia@usfq.edu.ec"),
        Solicitante("cap_carlos", "Capitan", "carlos@usfq.edu.ec"),
    ]:
        repo.guardar_solicitante(sol)

    pasarela = PasarelaPagosSimulada()
    cola = ColaMensajesSimulada()
    cache = CacheAsideDisponibilidad(reloj)
    almacen_idemp = AlmacenIdempotenciaCompartido()

    servicios = ServiciosReservaU(raiz, sedes, repo, repo, pasarela, cola, cache, reloj)
    worker_notif = WorkerNotificaciones(cola, sedes)
    worker_pagos = WorkerPagos(cola, servicios)

    instancias = [
        InstanciaAPI("API-1", servicios, almacen_idemp),
        InstanciaAPI("API-2", servicios, almacen_idemp),
        InstanciaAPI("API-3", servicios, almacen_idemp),
    ]
    lb = BalanceadorCarga(instancias)

    return {
        "lb": lb,
        "instancias": instancias,
        "reloj": reloj,
        "repo": repo,
        "cache": cache,
        "cola": cola,
        "worker_notif": worker_notif,
        "worker_pagos": worker_pagos,
        "pasarela": pasarela,
        "sms_sur": sms_sur,
        "sedes": sedes,
        "servicios": servicios,
    }


def ejecutar_escenario_3(usar_sqlite: bool) -> list:
    etiqueta = "SQLite" if usar_sqlite else "Memoria"
    env = construir_entorno(usar_sqlite=usar_sqlite)
    lb = env["lb"]
    salidas = []
    for i, inicio in enumerate(["10:00", "12:00", "14:00"], start=1):
        resp = lb.enviar_http(
            "POST",
            "/v2/reservas",
            {"recurso_id": "sala_201", "solicitante_id": "ana", "fecha": "2026-11-17", "inicio": inicio, "duracion_min": 60},
            {"Idempotency-Key": f"esc3-{etiqueta}-{i}"},
        )
        salidas.append((i, resp["status"]))
    return salidas


def main():
    print("=================================================================")
    print("          SIMULACIÓN INTEGRAL RESERVAU - PSET 3                  ")
    print("=================================================================\n")
    env = construir_entorno(usar_sqlite=False)
    lb: BalanceadorCarga = env["lb"]
    reloj: RelojSimulado = env["reloj"]
    repo: RepositorioEnMemoria = env["repo"]
    cache: CacheAsideDisponibilidad = env["cache"]
    worker_notif: WorkerNotificaciones = env["worker_notif"]
    worker_pagos: WorkerPagos = env["worker_pagos"]
    pasarela: PasarelaPagosSimulada = env["pasarela"]
    sms_sur: SMSSurNotificador = env["sms_sur"]

    # -----------------------------------------------------------------
    # ESCENARIO 1: Búsqueda unificada en 4 niveles del Composite
    # -----------------------------------------------------------------
    print("--- ESCENARIO 1: Búsqueda unificada (Composite) en 4 niveles ---")
    # Ocupamos sala_202 de 18:00 a 19:00 para que cada nivel devuelva un resultado distinto
    lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "sala_202", "solicitante_id": "luis", "fecha": "2026-11-17", "inicio": "18:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc1-prep"},
    )
    worker_notif.procesar_pendientes()

    for nivel, nodo_id in [
        ("Campus Norte", "campus_norte"),
        ("Biblioteca", "bib_norte"),
        ("Piso 2", "bib_p2"),
        ("Sala 201", "sala_201"),
    ]:
        r = lb.enviar_http(
            "GET",
            "/v2/disponibilidad",
            {"nodo_id": nodo_id, "fecha": "2026-11-17", "inicio": "18:00", "duracion_min": 60},
        )
        nombres = [x["id"] for x in r["body"]["disponibles"]]
        print(f"  [{nivel}] -> {len(nombres)} libres: {nombres}")

    # -----------------------------------------------------------------
    # ESCENARIO 2: Cancha divisible (Todo o Nada)
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 2: Media cancha ocupada rechaza cancha completa ---")
    r_mitad = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "cancha_prin_a", "solicitante_id": "ana", "fecha": "2026-11-17", "inicio": "19:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc2-mitad"},
    )
    print(f"  1. Reserva Mitad A -> HTTP {r_mitad['status']} ({r_mitad['body'].get('reserva_id')})")

    r_comp = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "cancha_prin", "solicitante_id": "luis", "fecha": "2026-11-17", "inicio": "19:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc2-comp"},
    )
    print(f"  2. Intento Cancha Completa -> HTTP {r_comp['status']}: {r_comp['body']['error']}")
    disp_b = lb.enviar_http(
        "GET",
        "/v2/disponibilidad",
        {"nodo_id": "cancha_prin_b", "fecha": "2026-11-17", "inicio": "19:00", "duracion_min": 60},
    )
    print(f"  3. Verificación Mitad B sigue intacta y libre -> {disp_b['body']['disponibles']}")
    worker_notif.procesar_pendientes()

    # -----------------------------------------------------------------
    # ESCENARIO 3: Límite de 2 reservas diarias por recurso
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 3: Máximo 2 reservas por día en el mismo recurso ---")
    resultados_esc3 = ejecutar_escenario_3(usar_sqlite=False)
    for num, st in resultados_esc3:
        print(f"  Intento #{num} en sala_201 el 2026-11-17 -> HTTP {st}")

    # -----------------------------------------------------------------
    # ESCENARIO 4: Lista de espera con oferta de 15 min y expiración
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 4: Lista de espera (expira 15 min -> pasa al 2do) ---")
    r_titular = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "sala_201", "solicitante_id": "ana", "fecha": "2026-11-18", "inicio": "10:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc4-titular"},
    )
    res_id_esc4 = r_titular["body"]["reserva_id"]
    lb.enviar_http(
        "POST",
        "/v2/lista-espera",
        {"recurso_id": "sala_201", "solicitante_id": "luis", "fecha": "2026-11-18", "inicio": "10:00", "duracion_min": 60},
    )
    lb.enviar_http(
        "POST",
        "/v2/lista-espera",
        {"recurso_id": "sala_201", "solicitante_id": "sofia", "fecha": "2026-11-18", "inicio": "10:00", "duracion_min": 60},
    )
    worker_notif.procesar_pendientes()

    r_canc = lb.enviar_http("POST", f"/v2/reservas/{res_id_esc4}/cancelar", {})
    oferta_1 = r_canc["body"]["oferta_id"]
    print(f"  1. Ana cancela -> Oferta {oferta_1} enviada a Luis (15 min).")
    worker_notif.procesar_pendientes()
    worker_pagos.procesar_pendientes()

    reloj.avanzar(minutes=16)
    nuevas = env["servicios"].avanzar_expiraciones("sala_201")
    oferta_2 = nuevas[0]
    print(f"  2. Pasan 16 minutos: oferta de Luis expira -> Oferta {oferta_2} pasa a Sofía.")
    worker_notif.procesar_pendientes()

    r_acep = lb.enviar_http(
        "POST",
        f"/v2/ofertas/{oferta_2}/aceptar",
        {"recurso_id": "sala_201", "solicitante_id": "sofia"},
    )
    print(f"  3. Sofía acepta oferta {oferta_2} -> HTTP {r_acep['status']} ({r_acep['body']})")
    worker_notif.procesar_pendientes()
    assert not any("ya no está disponible" in m for m in env["sedes"]["Norte"].crear_notificador().enviados)
    print("  4. Confirmado: Sofía NO recibió aviso de 'ya no está disponible'.")

    # -----------------------------------------------------------------
    # ESCENARIO 5: Cache-aside (50 consultas + invalidación por evento)
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 5: Cache-aside (50 consultas + invalidación) ---")
    reloj._actual = datetime(2026, 11, 18, 12, 0)
    cache.hits = 0
    cache.misses = 0
    repo.consultas_repositorio = 0
    for _ in range(50):
        lb.enviar_http(
            "GET",
            "/v2/disponibilidad",
            {"nodo_id": "sala_201", "fecha": "2026-11-19", "inicio": "11:00", "duracion_min": 60},
        )
    print(f"  Tras 50 consultas idénticas -> Hits caché: {cache.hits}, Misses: {cache.misses}, Consultas a BD: {repo.consultas_repositorio}")

    lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "sala_201", "solicitante_id": "ana", "fecha": "2026-11-19", "inicio": "11:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc5-inv"},
    )
    worker_notif.procesar_pendientes()
    r_post = lb.enviar_http(
        "GET",
        "/v2/disponibilidad",
        {"nodo_id": "sala_201", "fecha": "2026-11-19", "inicio": "11:00", "duracion_min": 60},
    )
    print(f"  Tras reservar (evento 'ocupada' invalida caché) -> Origen: {r_post['body']['origen']}, Libres: {r_post['body']['disponibles']}")

    # -----------------------------------------------------------------
    # ESCENARIO 6: Caída de proveedor SMS Sur -> Cola + Reintentos + DLQ
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 6: Resiliencia de notificaciones y Dead Letter Queue ---")
    sms_sur.caido = True
    r_sur = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "cancha_sur_1", "solicitante_id": "ana", "fecha": "2026-11-19", "inicio": "15:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc6-sur"},
    )
    print(f"  1. SMS Sur caído, pero reserva se confirma sin error -> HTTP {r_sur['status']}")
    print(f"  2. Intento envío con proveedor caído -> {worker_notif.procesar_pendientes()}")
    sms_sur.caido = False
    print(f"  3. Proveedor SMS Sur se recupera -> {worker_notif.procesar_pendientes()}")

    # Segundo mensaje que falla 3 veces consecutivas y pasa a DLQ
    sms_sur.caido = True
    env["cola"].publicar("notificaciones", {"sede": "Sur", "destinatario": "ana@usfq.edu.ec", "mensaje": "Aviso crítico"})
    for intento in range(1, 4):
        print(f"  4.{intento} Reintento worker -> {worker_notif.procesar_pendientes()}")
    print(f"  5. Mensajes en DLQ tras 3 fallos: {len(env['cola'].dlq)} -> {env['cola'].dlq[0]['payload']['mensaje']}")
    sms_sur.caido = False

    # -----------------------------------------------------------------
    # ESCENARIO 7: Idempotencia en cobro ante pérdida de respuesta + 422
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 7: Cobro idempotente y rechazo 422 ---")
    pasarela.cargos_efectuados.clear()
    pasarela.perdidas_respuesta_pendientes = 2
    clave_pago = "pay-key-777"
    cuerpo_pago = {"pagador_id": "luis", "monto": "5.00", "moneda": "USD"}

    for intento in range(1, 4):
        try:
            r_p = lb.enviar_http("POST", "/v2/pagos", cuerpo_pago, {"Idempotency-Key": clave_pago})
            print(f"  Intento #{intento} -> HTTP {r_p['status']} ({r_p['body']})")
        except TimeoutError as e:
            print(f"  Intento #{intento} -> {e}")

    print(f"  Total cargos reales en tarjeta de Luis: {len(pasarela.cargos_efectuados)}")
    r_422 = lb.enviar_http(
        "POST",
        "/v2/pagos",
        {"pagador_id": "luis", "monto": "10.00", "moneda": "USD"},
        {"Idempotency-Key": clave_pago},
    )
    print(f"  Misma clave con monto distinto -> HTTP {r_422['status']}: {r_422['body']['error']}")

    # -----------------------------------------------------------------
    # ESCENARIO 8: Reembolso vs Retención de garantía vía ColaPagos
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 8: Reembolso (a tiempo) y Retención (no-show) vía Cola ---")
    # Reserva A (a tiempo -> reembolso)
    reloj._actual = datetime(2026, 11, 19, 10, 0)
    ra = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "cancha_sur_1", "solicitante_id": "luis", "fecha": "2026-11-20", "inicio": "10:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc8-a"},
    )
    id_a = ra["body"]["reserva_id"]
    lb.enviar_http("POST", f"/v2/reservas/{id_a}/cancelar", {})
    print(f"  1. Cancelación a tiempo ({id_a}) -> ColaPagos: {worker_pagos.procesar_pendientes()}")

    # Reserva B (faltando 30 min -> NO-SHOW -> retención)
    rb = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "cancha_sur_1", "solicitante_id": "sofia", "fecha": "2026-11-20", "inicio": "12:00", "duracion_min": 60},
        {"Idempotency-Key": "k-esc8-b"},
    )
    id_b = rb["body"]["reserva_id"]
    reloj._actual = datetime(2026, 11, 20, 11, 30)  # 30 minutos antes -> NO-SHOW
    lb.enviar_http("POST", f"/v2/reservas/{id_b}/cancelar", {})
    print(f"  2. Cancelación tardía NO-SHOW ({id_b}) -> ColaPagos: {worker_pagos.procesar_pendientes()}")
    worker_notif.procesar_pendientes()

    # -----------------------------------------------------------------
    # ESCENARIO 9: Interoperabilidad API /v1/ y /v2/
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 9: Versionado /v1/ (hora entera) y /v2/ (90 min) ---")
    r_v1 = lb.enviar_http(
        "POST",
        "/v1/reservas",
        {"recurso_id": "balon_01", "solicitante_id": "ana", "fecha": "2026-11-21", "hora": 18},
        {"Idempotency-Key": "k-esc9-v1"},
    )
    r_v2 = lb.enviar_http(
        "POST",
        "/v2/reservas",
        {"recurso_id": "sala_201", "solicitante_id": "luis", "fecha": "2026-11-21", "inicio": "18:30", "duracion_min": 90},
        {"Idempotency-Key": "k-esc9-v2"},
    )
    id_v1 = r_v1["body"]["reserva_id"]
    id_v2 = r_v2["body"]["reserva_id"]

    lee_v1_desde_v2 = lb.enviar_http("GET", f"/v2/reservas/{id_v1}")["body"]
    lee_v2_desde_v1 = lb.enviar_http("GET", f"/v1/reservas/{id_v2}")["body"]
    print(f"  Creada en /v1/, leída en /v2/ -> inicio={lee_v1_desde_v2['inicio']}, duracion_min={lee_v1_desde_v2['duracion_min']}")
    print(f"  Creada en /v2/, leída en /v1/ -> hora={lee_v2_desde_v1['hora']}")
    worker_notif.procesar_pendientes()

    # -----------------------------------------------------------------
    # ESCENARIO 10: Caída de instancia durante cobro y failover sin doble cargo
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 10: Caída de instancia en reintento y failover ---")
    pasarela.cargos_efectuados.clear()
    # Programamos que la siguiente instancia saludable (API-2 en Round-Robin) caiga justo tras cobrar
    siguiente_inst = env["instancias"][lb._indice % len(env["instancias"])]
    siguiente_inst.caer_en_siguiente_peticion = True

    clave_failover = "pay-failover-999"
    cuerpo_failover = {"pagador_id": "sofia", "monto": "5.00", "moneda": "USD"}
    try:
        lb.enviar_http("POST", "/v2/pagos", cuerpo_failover, {"Idempotency-Key": clave_failover})
    except ErrorInstanciaCaida as e:
        print(f"  1. Falla detectada: {e}")

    r_reintento = lb.enviar_http("POST", "/v2/pagos", cuerpo_failover, {"Idempotency-Key": clave_failover})
    print(f"  2. Reintento enrutado a {r_reintento['instancia']} -> HTTP {r_reintento['status']} ({r_reintento['body']})")
    print(f"  3. Total cargos reales en pasarela: {len(pasarela.cargos_efectuados)} (sin cobro duplicado)")

    # -----------------------------------------------------------------
    # ESCENARIO 11: Paridad entre RepositorioEnMemoria y RepositorioSQLite
    # -----------------------------------------------------------------
    print("\n--- ESCENARIO 11: Paridad Memoria vs SQLite en Escenario 3 ---")
    out_mem = ejecutar_escenario_3(usar_sqlite=False)
    out_sql = ejecutar_escenario_3(usar_sqlite=True)
    print(f"  Salida Memoria: {out_mem}")
    print(f"  Salida SQLite : {out_sql}")
    assert out_mem == out_sql
    print("  Resultado: IDÉNTICO en ambos adaptadores de persistencia.")

    print("\n=================================================================")
    print("       TODOS LOS 11 ESCENARIOS EJECUTADOS EXITOSAMENTE            ")
    print("=================================================================")


if __name__ == "__main__":
    main()