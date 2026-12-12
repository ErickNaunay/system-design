from datetime import datetime
from threading import Barrier, Thread

from adaptadores import (
    AlmacenIdempotenciaCompartido,
    BalanceadorRoundRobin,
    CacheDisponibilidad,
    CatalogoCompartido,
    ClienteHTTPSimulado,
    ColaDeMensajes,
    FabricaCampusNorte,
    FabricaCampusSur,
    InstanciaAPI,
    PasarelaPagosSimulada,
    RedInestableSimulada,
    RelojSimulado,
    RepositorioGarantiasCompartido,
    RepositorioReservasEnMemoria,
    RepositorioReservasSQLite,
    TrabajadorNotificaciones,
    TrabajadorPagos,
    construir_familia_sede,
)
from casos_de_uso import (
    AceptarOfertaEsperaCasoUso,
    BuscarEspaciosDisponibles,
    CancelarReservaCasoUso,
    CobrarGarantiaCasoUso,
    ConsultarReservaCasoUso,
    LiquidarGarantiaPorEventoCasoUso,
    ReservarEspacioCasoUso,
    UnirseListaEsperaCasoUso,
)
from dominio import (
    Administrador,
    BLOQUE_CANCHA,
    BLOQUE_EQUIPO,
    BLOQUE_SALA,
    CanchaDivisible,
    Capitan,
    ContenedorEspacio,
    EquipoOficial,
    Estudiante,
    ListaDeEspera,
    RecursoReservable,
)


INSTANTE_BASE = datetime(2026, 11, 9, 8, 0)


def construir_arboles_y_actores(sede_norte, sede_sur):
    campus_norte = ContenedorEspacio("CAMPUS-NORTE", "Campus Norte", sede_norte)

    biblioteca = ContenedorEspacio("BIBLIOTECA", "Biblioteca Central", sede_norte)
    piso_1 = ContenedorEspacio("PISO-1", "Piso 1 Biblioteca", sede_norte)
    sala_101 = RecursoReservable("SALA-101", "Sala de Estudio 101", "sala", sede_norte, BLOQUE_SALA)
    proy_101 = RecursoReservable("PROY-101", "Proyector Sala 101", "proyector", sede_norte, BLOQUE_EQUIPO)
    sala_101.agregar_subrecurso(proy_101)
    sala_102 = RecursoReservable("SALA-102", "Sala de Estudio 102", "sala", sede_norte, BLOQUE_SALA)
    piso_1.agregar(sala_101).agregar(sala_102)

    piso_2 = ContenedorEspacio("PISO-2", "Piso 2 Biblioteca", sede_norte)
    sala_201 = RecursoReservable("SALA-201", "Sala de Estudio 201", "sala", sede_norte, BLOQUE_SALA)
    piso_2.agregar(sala_201)
    biblioteca.agregar(piso_1).agregar(piso_2)

    complejo_norte = ContenedorEspacio("COMPLEJO-NORTE", "Complejo Deportivo Norte", sede_norte)
    cancha_principal = CanchaDivisible("CANCHA-P", "Cancha Principal Divisible", sede_norte)
    cancha_n2 = RecursoReservable("CANCHA-N2", "Cancha Norte 2", "cancha", sede_norte, BLOQUE_CANCHA)
    balon_n1 = RecursoReservable("BALON-N1", "Balon Oficial 1", "equipo", sede_norte, BLOQUE_EQUIPO)
    red_n1 = RecursoReservable("RED-N1", "Red Portatil 1", "equipo", sede_norte, BLOQUE_EQUIPO)
    chaleco_n1 = RecursoReservable("CHALECO-N1", "Juego Chalecos 1", "equipo", sede_norte, BLOQUE_EQUIPO)
    (
        complejo_norte.agregar(cancha_principal)
        .agregar(cancha_n2)
        .agregar(balon_n1)
        .agregar(red_n1)
        .agregar(chaleco_n1)
    )
    campus_norte.agregar(biblioteca).agregar(complejo_norte)

    campus_sur = ContenedorEspacio("CAMPUS-SUR", "Campus Sur", sede_sur)
    complejo_sur = ContenedorEspacio("COMPLEJO-SUR", "Complejo Deportivo Sur", sede_sur)
    cancha_s1 = RecursoReservable("CANCHA-S1", "Cancha Sur 1", "cancha", sede_sur, BLOQUE_CANCHA)
    complejo_sur.agregar(cancha_s1)
    campus_sur.agregar(complejo_sur)

    solicitantes = [
        Estudiante("EST-001", sede_base="Norte"),
        Estudiante("EST-002", sede_base="Norte"),
        Estudiante("EST-003", sede_base="Norte"),
        Estudiante("EST-004", sede_base="Sur"),
        Estudiante("EST-FALLO-SMS", sede_base="Sur"),
        Capitan("CAP-001", EquipoOficial("Tigres USFQ", "Futbol"), sede_base="Norte"),
    ]
    admins = [Administrador("ADM-001")]
    return [campus_norte, campus_sur], solicitantes, admins


def armar_sistema(usar_sqlite: bool = False, emitir=print):
    reloj = RelojSimulado(INSTANTE_BASE)
    sede_norte, notif_norte = construir_familia_sede(FabricaCampusNorte(), emitir=emitir)
    sede_sur, notif_sur = construir_familia_sede(FabricaCampusSur(), emitir=emitir)

    raices, solicitantes, admins = construir_arboles_y_actores(sede_norte, sede_sur)
    catalogo = CatalogoCompartido(raices, solicitantes, admins)

    if usar_sqlite:
        repo_reservas = RepositorioReservasSQLite(catalogo, ruta_db=":memory:")
    else:
        repo_reservas = RepositorioReservasEnMemoria(catalogo)

    repo_garantias = RepositorioGarantiasCompartido()
    pasarela = PasarelaPagosSimulada(emitir=emitir)
    cola_notificaciones = ColaDeMensajes("cola-notificaciones")
    cola_dlq = ColaDeMensajes("cola-mensajes-muertos")
    cola_pagos = ColaDeMensajes("cola-eventos-pagos")
    cache = CacheDisponibilidad(ttl_segundos=60, emitir=emitir)
    almacen_idem = AlmacenIdempotenciaCompartido()

    def publicar_aviso_espera(aviso):
        nodo = catalogo.buscar_nodo(aviso.recurso_id)
        sede = nodo.sede.codigo if nodo is not None else "Norte"
        cola_notificaciones.publicar(
            {
                "destinatario_id": aviso.destinatario_id,
                "sede": sede,
                "tipo_espera": aviso.tipo,
                "mensaje": aviso.mensaje,
            }
        )

    def validar_elegibilidad(candidato_id, recurso_id, franja, ahora):
        est = catalogo.solicitantes.get(candidato_id)
        nodo = catalogo.buscar_nodo(recurso_id)
        if est is None or nodo is None or est.esta_suspendido(ahora):
            return False
        repo_reservas.sincronizar_calendario(nodo.calendario)
        return nodo.calendario.contar_reservas_dia(candidato_id, franja.fecha) < 2

    lista_espera = ListaDeEspera(
        obtener_ahora=reloj.ahora,
        publicar_aviso=publicar_aviso_espera,
        validar_elegibilidad=validar_elegibilidad,
    )

    for raiz in raices:
        cache.suscribir_en_arbol(raiz)
        for hoja in raiz.obtener_recursos_hoja():
            hoja.calendario.suscribir("liberada", lista_espera)
            hoja.calendario.suscribir("ocupada", lista_espera)

    cu_buscar = BuscarEspaciosDisponibles(repo_reservas, cache, reloj, emitir=emitir)
    cu_reservar = ReservarEspacioCasoUso(
        repo_reservas, repo_garantias, pasarela, cola_notificaciones, reloj, emitir=emitir
    )
    cu_cancelar = CancelarReservaCasoUso(
        repo_reservas, cola_notificaciones, cola_pagos, reloj, emitir=emitir
    )
    cu_consultar = ConsultarReservaCasoUso(repo_reservas)
    cu_pagos = CobrarGarantiaCasoUso(repo_garantias, pasarela, emitir=emitir)
    cu_liquidar = LiquidarGarantiaPorEventoCasoUso(repo_garantias, pasarela, emitir=emitir)
    cu_unirse_espera = UnirseListaEsperaCasoUso(repo_reservas, lista_espera, reloj, emitir=emitir)
    cu_aceptar_oferta = AceptarOfertaEsperaCasoUso(
        repo_reservas, repo_garantias, pasarela, lista_espera, cola_notificaciones, reloj, emitir=emitir
    )

    instancias = [
        InstanciaAPI(
            nombre=f"api-{i}",
            almacen_idempotencia=almacen_idem,
            cu_buscar=cu_buscar,
            cu_reservar=cu_reservar,
            cu_cancelar=cu_cancelar,
            cu_consultar_reserva=cu_consultar,
            cu_pagos=cu_pagos,
            cu_unirse_espera=cu_unirse_espera,
            cu_aceptar_oferta=cu_aceptar_oferta,
            revisar_vencimientos_fn=lista_espera.revisar_vencimientos,
        )
        for i in (1, 2, 3)
    ]
    balanceador = BalanceadorRoundRobin(instancias)

    trabajador_notif = TrabajadorNotificaciones(
        cola_notificaciones=cola_notificaciones,
        cola_mensajes_muertos=cola_dlq,
        notificadores_por_sede={"Norte": notif_norte, "Sur": notif_sur},
        max_intentos=3,
        emitir=emitir,
    )
    trabajador_pagos = TrabajadorPagos(cola_pagos, cu_liquidar, emitir=emitir)

    return {
        "balanceador": balanceador,
        "cliente": ClienteHTTPSimulado(balanceador),
        "instancias": instancias,
        "reloj": reloj,
        "repo_reservas": repo_reservas,
        "repo_garantias": repo_garantias,
        "pasarela": pasarela,
        "cache": cache,
        "cola_notificaciones": cola_notificaciones,
        "cola_dlq": cola_dlq,
        "cola_pagos": cola_pagos,
        "notif_norte": notif_norte,
        "notif_sur": notif_sur,
        "trabajador_notif": trabajador_notif,
        "trabajador_pagos": trabajador_pagos,
        "lista_espera": lista_espera,
        "almacen_idem": almacen_idem,
    }


def encabezado(numero: int, descripcion: str) -> None:
    print("\n" + "=" * 78)
    print(f"ESCENARIO {numero}: {descripcion}")
    print("=" * 78)


def ejecutar_escenario_tope_diario(usar_sqlite: bool = False, mostrar: bool = True) -> list:
    lineas = []

    def registrar(msg: str) -> None:
        lineas.append(msg)
        if mostrar:
            print(msg)

    env = armar_sistema(usar_sqlite=usar_sqlite, emitir=registrar)
    cliente = env["cliente"]

    r1 = cliente.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={
            "solicitante": "EST-001",
            "recurso": "SALA-101",
            "fecha": "2026-11-10",
            "inicio": "09:00",
            "duracion_min": 60,
        },
    )
    r2 = cliente.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={
            "solicitante": "EST-001",
            "recurso": "SALA-101",
            "fecha": "2026-11-10",
            "inicio": "11:00",
            "duracion_min": 60,
        },
    )
    r3 = cliente.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={
            "solicitante": "EST-001",
            "recurso": "SALA-101",
            "fecha": "2026-11-10",
            "inicio": "15:00",
            "duracion_min": 60,
        },
    )
    assert r1.estado == 201 and r2.estado == 201 and r3.estado == 409
    registrar(f"Resultado reservas secuenciales: R1={r1.estado}, R2={r2.estado}, R3={r3.estado} ({r3.cuerpo['error']})")
    return lineas


def simular() -> None:
    # ------------------------------------------------------------------
    # ESCENARIO 1: Composite multinivel (campus, biblioteca, piso, sala)
    # ------------------------------------------------------------------
    encabezado(1, "Busqueda uniforme de 18:00 a 19:00 en campus, biblioteca, piso y sala")
    env1 = armar_sistema()
    cli1 = env1["cliente"]
    niveles = ["CAMPUS-NORTE", "BIBLIOTECA", "PISO-1", "SALA-101"]
    conteos = []
    for nodo in niveles:
        resp = cli1.enviar(
            "GET",
            "/v2/disponibilidad",
            query={"nodo": nodo, "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
        )
        assert resp.estado == 200
        disp = resp.cuerpo["disponibles"]
        conteos.append(len(disp))
        print(f"  -> {nodo}: {len(disp)} libres = {disp}")
    assert len(set(conteos)) == 4 and conteos[0] > conteos[1] > conteos[2] > conteos[3] > 0
    print("VALIDACION ESCENARIO 1: los 4 niveles respondieron con la misma consulta y resultados distintos.")

    # ------------------------------------------------------------------
    # ESCENARIO 2: Cancha divisible todo o nada
    # ------------------------------------------------------------------
    encabezado(2, "Reserva de media cancha principal y rechazo de cancha completa sin alterar nada")
    env2 = armar_sistema()
    cli2 = env2["cliente"]
    mitad = cli2.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={
            "solicitante": "EST-001",
            "recurso": "CANCHA-P-A",
            "fecha": "2026-11-10",
            "inicio": "18:00",
            "duracion_min": 60,
        },
    )
    assert mitad.estado == 201
    cargos_antes = len(env2["pasarela"].cargos)
    completa = cli2.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={
            "solicitante": "EST-002",
            "recurso": "CANCHA-P",
            "fecha": "2026-11-10",
            "inicio": "18:00",
            "duracion_min": 60,
        },
    )
    disp_p = cli2.enviar(
        "GET",
        "/v2/disponibilidad",
        query={"nodo": "CANCHA-P", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert completa.estado == 409
    assert disp_p.cuerpo["disponibles"] == ["CANCHA-P-B"]
    assert len(env2["pasarela"].cargos) == cargos_antes
    print(f"VALIDACION ESCENARIO 2: cancha completa rechazada ({completa.estado}); CANCHA-P-B sigue libre y sin cargos extra.")

    # ------------------------------------------------------------------
    # ESCENARIO 3: Limite diario de 2 reservas + concurrencia 2 telefonos
    # ------------------------------------------------------------------
    encabezado(3, "Tercera reserva rechazada por el agregado y prueba concurrente desde dos telefonos")
    ejecutar_escenario_tope_diario(usar_sqlite=False, mostrar=True)

    env3_conc = armar_sistema(emitir=lambda _: None)
    cli3 = env3_conc["cliente"]
    assert cli3.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-002", "recurso": "SALA-102", "fecha": "2026-11-10", "inicio": "08:00", "duracion_min": 60},
    ).estado == 201
    barrera = Barrier(2)
    codigos_hilos = [None, None]

    def enviar_desde_telefono(idx: int, inicio_hm: str):
        barrera.wait(timeout=5)
        cod = cli3.enviar(
            "POST",
            "/v2/reservas",
            cuerpo={"solicitante": "EST-002", "recurso": "SALA-102", "fecha": "2026-11-10", "inicio": inicio_hm, "duracion_min": 60},
        ).estado
        codigos_hilos[idx] = cod

    t1 = Thread(target=enviar_desde_telefono, args=(0, "10:00"))
    t2 = Thread(target=enviar_desde_telefono, args=(1, "12:00"))
    t1.start()
    t2.start()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert sorted(codigos_hilos) == [201, 409]
    print(f"VALIDACION ESCENARIO 3: concurrencia desde 2 telefonos -> respuestas {sorted(codigos_hilos)} (maximo 2 reservas en el dia).")

    # ------------------------------------------------------------------
    # ESCENARIO 4: Lista de espera con oferta de 15 min y sin falso aviso
    # ------------------------------------------------------------------
    encabezado(4, "Lista de espera: vence oferta de 15 min del 1.o, acepta el 2.o sin aviso falso")
    env4 = armar_sistema()
    cli4 = env4["cliente"]
    titular = cli4.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-001", "recurso": "CANCHA-N2", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    id_res_inicial = titular.cuerpo["id"]

    e1 = cli4.enviar(
        "POST",
        "/v2/lista-espera",
        cuerpo={"solicitante": "EST-002", "recurso": "CANCHA-N2", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    e2 = cli4.enviar(
        "POST",
        "/v2/lista-espera",
        cuerpo={"solicitante": "EST-003", "recurso": "CANCHA-N2", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert e1.cuerpo["posicion"] == 1 and e2.cuerpo["posicion"] == 2

    canc = cli4.enviar("DELETE", f"/v2/reservas/{id_res_inicial}", cuerpo={"actor": "EST-001"})
    assert canc.estado == 200 and canc.cuerpo["libero_franja"] is True

    print("[Simulacion] Avanzando 15 minutos en el reloj simulado sin que EST-002 acepte...")
    env4["reloj"].avanzar_minutos(15)
    venc = cli4.enviar("POST", "/v2/lista-espera/vencimientos", cuerpo={})
    assert venc.estado == 200 and len(venc.cuerpo["ofertas_vencidas"]) == 1

    aceptada = cli4.enviar(
        "POST",
        "/v2/lista-espera/aceptar",
        cuerpo={"solicitante": "EST-003", "recurso": "CANCHA-N2", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert aceptada.estado == 201
    env4["trabajador_notif"].drenar_disponibles()

    mensajes_est3 = [m for dest, m, _ in env4["notif_norte"].entregados if dest == "EST-003"]
    assert len(mensajes_est3) == 2
    assert all("ya no está disponible" not in m for m in mensajes_est3)
    print(f"VALIDACION ESCENARIO 4: EST-003 acepto ({aceptada.cuerpo['id']}) y recibio 0 avisos de 'ya no esta disponible'.")

    # ------------------------------------------------------------------
    # ESCENARIO 5: 50 consultas en cache-aside + invalidacion por evento
    # ------------------------------------------------------------------
    encabezado(5, "50 consultas de disponibilidad (cache-aside) + invalidacion inmediata al reservar")
    env5 = armar_sistema()
    cli5 = env5["cliente"]
    for i in range(50):
        r = cli5.enviar(
            "GET",
            "/v2/disponibilidad",
            query={
                "nodo": "BIBLIOTECA",
                "fecha": "2026-11-10",
                "inicio": "18:00",
                "duracion_min": 60,
                "silencioso": i > 0,
            },
        )
        assert r.estado == 200
    lecturas_50 = env5["repo_reservas"].consultas_disponibilidad
    print(f"Consultas totales enviadas: 50 | Lecturas reales al repositorio: {lecturas_50} | Cache hits: {env5['cache'].hits}")
    assert lecturas_50 == 1 and env5["cache"].hits == 49

    res_inv = cli5.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-001", "recurso": "SALA-101", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert res_inv.estado == 201
    actualizada = cli5.enviar(
        "GET",
        "/v2/disponibilidad",
        query={"nodo": "BIBLIOTECA", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert "SALA-101" not in actualizada.cuerpo["disponibles"]
    assert env5["repo_reservas"].consultas_disponibilidad == 2
    print(f"VALIDACION ESCENARIO 5: tras reservar SALA-101, consulta devuelve {actualizada.cuerpo['disponibles']} (lecturas repo = 2).")

    # ------------------------------------------------------------------
    # ESCENARIO 6: Proveedor SMS Sur caido + recuperacion + DLQ tras 3 intentos
    # ------------------------------------------------------------------
    encabezado(6, "Proveedor SMS de Campus Sur caido, entrega diferida y paso a DLQ tras 3 intentos")
    env6 = armar_sistema()
    cli6 = env6["cliente"]
    env6["notif_sur"].caido = True
    print("[Simulacion] Proveedor SMS de Campus Sur marcado como CAIDO.")

    r_sur = cli6.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-004", "recurso": "CANCHA-S1", "fecha": "2026-11-10", "inicio": "18:00", "duracion_min": 60},
    )
    assert r_sur.estado == 201
    assert env6["trabajador_notif"].procesar_uno() == "reintentar_luego"
    env6["cola_notificaciones"].vencer_visibilidad()

    env6["notif_sur"].caido = False
    print("[Simulacion] Proveedor SMS de Campus Sur RECUPERADO; procesando cola...")
    assert env6["trabajador_notif"].procesar_uno() == "entregado"
    assert len(env6["notif_sur"].entregados) == 1

    env6["notif_sur"].destinatarios_con_fallo.add("EST-FALLO-SMS")
    r_dlq = cli6.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-FALLO-SMS", "recurso": "CANCHA-S1", "fecha": "2026-11-10", "inicio": "19:00", "duracion_min": 60},
    )
    assert r_dlq.estado == 201
    for intento in range(1, 4):
        estado_proc = env6["trabajador_notif"].procesar_uno()
        if intento < 3:
            assert estado_proc == "reintentar_luego"
            env6["cola_notificaciones"].vencer_visibilidad()
        else:
            assert estado_proc == "dlq"
    assert env6["cola_dlq"].cantidad_disponibles() == 1 and env6["cola_notificaciones"].cantidad_disponibles() == 0
    print(f"VALIDACION ESCENARIO 6: reserva nunca fallo; primer SMS entregado al volver y segundo enviado a DLQ ({env6['cola_dlq'].cantidad_disponibles()} en DLQ).")

    # ------------------------------------------------------------------
    # ESCENARIO 7: Cobro idempotente con 2 respuestas perdidas + 422 distinto monto
    # ------------------------------------------------------------------
    encabezado(7, "Cobro de garantia con 2 respuestas perdidas en la red (1 cargo) y 422 con otro monto")
    env7 = armar_sistema()
    red7 = RedInestableSimulada(env7["balanceador"], respuestas_a_perder=2)
    cli7 = ClienteHTTPSimulado(red7, max_intentos=4)

    pago_ok = cli7.enviar(
        "POST",
        "/v2/pagos",
        cuerpo={"titular": "EST-001", "id_reserva": "PRE-RES-7", "monto_centavos": 500, "moneda": "USD"},
        cabeceras={"Idempotency-Key": "idem-garantia-007"},
    )
    assert pago_ok.estado == 201
    assert red7.entregas_al_balanceador == 3
    assert len(env7["pasarela"].cargos_de("EST-001")) == 1

    pago_422 = cli7.enviar(
        "POST",
        "/v2/pagos",
        cuerpo={"titular": "EST-001", "id_reserva": "PRE-RES-7", "monto_centavos": 900, "moneda": "USD"},
        cabeceras={"Idempotency-Key": "idem-garantia-007"},
    )
    assert pago_422.estado == 422
    assert len(env7["pasarela"].cargos_de("EST-001")) == 1
    print(f"VALIDACION ESCENARIO 7: 3 entregas por red inestable -> 1 unico cargo; otro monto con misma clave -> {pago_422.estado}.")

    # ------------------------------------------------------------------
    # ESCENARIO 8: Cancelacion a tiempo reembolsa y no-show retiene por cola
    # ------------------------------------------------------------------
    encabezado(8, "Cancelacion a tiempo reembolsa garantia y no-show la retiene mediante cola hacia Pagos")
    env8 = armar_sistema()
    cli8 = env8["cliente"]
    res_temprana = cli8.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-001", "recurso": "CANCHA-N2", "fecha": "2026-11-09", "inicio": "14:00", "duracion_min": 60},
    )
    res_tardia = cli8.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-002", "recurso": "CANCHA-N2", "fecha": "2026-11-09", "inicio": "16:00", "duracion_min": 60},
    )
    id_temp = res_temprana.cuerpo["id"]
    id_tard = res_tardia.cuerpo["id"]

    c_temp = cli8.enviar("DELETE", f"/v2/reservas/{id_temp}", cuerpo={"actor": "EST-001"})
    env8["reloj"].fijar(datetime(2026, 11, 9, 15, 0))
    c_tard = cli8.enviar("DELETE", f"/v2/reservas/{id_tard}", cuerpo={"actor": "EST-002"})
    assert c_temp.cuerpo["estado"] == "Cancelada" and c_tard.cuerpo["estado"] == "NoShow"

    assert env8["repo_garantias"].buscar_por_reserva(id_temp).estado == "Cobrada"
    assert env8["repo_garantias"].buscar_por_reserva(id_tard).estado == "Cobrada"

    liquidaciones = env8["trabajador_pagos"].procesar_pendientes()
    g_temp = env8["repo_garantias"].buscar_por_reserva(id_temp)
    g_tard = env8["repo_garantias"].buscar_por_reserva(id_tard)
    assert g_temp.estado == "Reembolsada" and g_tard.estado == "Retenida"
    assert len(env8["pasarela"].reembolsos_de("EST-001")) == 1 and len(env8["pasarela"].reembolsos_de("EST-002")) == 0
    print(f"VALIDACION ESCENARIO 8: {liquidaciones} -> {id_temp}={g_temp.estado}, {id_tard}={g_tard.estado}.")

    # ------------------------------------------------------------------
    # ESCENARIO 9: Coexistencia e interoperabilidad entre /v1/ y /v2/
    # ------------------------------------------------------------------
    encabezado(9, "Reserva en /v1/ (hora entera) y de 90 min en sala en /v2/, leidas de forma cruzada")
    env9 = armar_sistema()
    cli9 = env9["cliente"]
    creada_v1 = cli9.enviar(
        "POST",
        "/v1/reservas",
        cuerpo={"solicitante": "EST-001", "recurso": "CANCHA-N2", "fecha": "2026-11-12", "hora": 18},
    )
    creada_v2 = cli9.enviar(
        "POST",
        "/v2/reservas",
        cuerpo={"solicitante": "EST-002", "recurso": "SALA-101", "fecha": "2026-11-12", "inicio": "18:30", "duracion_min": 90},
    )
    assert creada_v1.estado == 201 and creada_v2.estado == 201

    leida_en_v2 = cli9.enviar("GET", f"/v2/reservas/{creada_v1.cuerpo['id']}")
    leida_en_v1 = cli9.enviar("GET", f"/v1/reservas/{creada_v2.cuerpo['id']}")
    assert leida_en_v2.cuerpo["inicio"] == "18:00" and leida_en_v2.cuerpo["duracion_min"] == 60
    assert leida_en_v1.cuerpo["hora"] == 18 and leida_en_v1.cuerpo["horas_equivalentes"] == 1.5
    print(f"  /v1/ leida desde /v2/: {leida_en_v2.cuerpo}")
    print(f"  /v2/ leida desde /v1/: {leida_en_v1.cuerpo}")
    print("VALIDACION ESCENARIO 9: ambas versiones operan sobre las mismas reservas en su propio contrato.")

    # ------------------------------------------------------------------
    # ESCENARIO 10: Instancia cae en pleno reintento de cobro; otra responde sin doble cargo
    # ------------------------------------------------------------------
    encabezado(10, "Caida de instancia durante reintento de cobro; otra instancia responde sin doble cobro")
    env10 = armar_sistema()
    instancias_vistas = []

    def tumbar_primera_instancia(intento_num: int, respuesta_perdida):
        nombre_inst = respuesta_perdida.cabeceras["X-Instancia"]
        instancias_vistas.append(nombre_inst)
        for inst in env10["instancias"]:
            if inst.nombre == nombre_inst:
                inst.caer()
                print(f"[Simulacion] Respuesta del intento #{intento_num} perdida; instancia {nombre_inst} CAYO.")

    red10 = RedInestableSimulada(env10["balanceador"], respuestas_a_perder=1, al_perder_respuesta=tumbar_primera_instancia)
    cli10 = ClienteHTTPSimulado(red10, max_intentos=3)
    resp_reintento = cli10.enviar(
        "POST",
        "/v2/pagos",
        cuerpo={"titular": "EST-004", "id_reserva": "PRE-RES-10", "monto_centavos": 500, "moneda": "USD"},
        cabeceras={"Idempotency-Key": "idem-failover-010"},
    )
    instancia_final = resp_reintento.cabeceras["X-Instancia"]
    assert resp_reintento.estado == 201
    assert instancia_final != instancias_vistas[0]
    assert len(env10["pasarela"].cargos_de("EST-004")) == 1
    for inst in env10["instancias"]:
        assert "_registros" not in inst.__dict__ and "_reservas" not in inst.__dict__
    print(
        f"VALIDACION ESCENARIO 10: primer intento en {instancias_vistas[0]} (caida), reintento atendido por {instancia_final}; cargos totales = 1."
    )

    # ------------------------------------------------------------------
    # ESCENARIO 11: Escenario 3 en Memoria vs SQLite con la misma salida
    # ------------------------------------------------------------------
    encabezado(11, "Escenario 3 ejecutado con RepositorioEnMemoria y con RepositorioSQLite (misma salida)")
    print("--- Corrida A: RepositorioReservasEnMemoria ---")
    salida_memoria = ejecutar_escenario_tope_diario(usar_sqlite=False, mostrar=True)
    print("--- Corrida B: RepositorioReservasSQLite (sqlite3) ---")
    salida_sqlite = ejecutar_escenario_tope_diario(usar_sqlite=True, mostrar=True)
    assert salida_memoria == salida_sqlite
    print(f"VALIDACION ESCENARIO 11: salidas identicas linea por linea ({len(salida_memoria)} lineas) entre Memoria y SQLite.")

    print("\n" + "=" * 78)
    print("SIMULACION PSET 3 COMPLETADA CON EXITO: LOS 11 ESCENARIOS PASARON.")
    print("=" * 78)


if __name__ == "__main__":
    simular()
