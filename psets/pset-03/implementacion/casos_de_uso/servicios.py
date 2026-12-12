from dominio.espacios import CanchaDivisible, RecursoReservable
from dominio.lista_espera import ListaDeEspera
from dominio.pagos import Garantia
from dominio.politicas import ConfiguracionReglas
from dominio.valores import Dinero, FranjaHoraria
from casos_de_uso.puertos import (
    CacheDisponibilidadPuerto,
    ColaPublicacion,
    PasarelaPagos,
    Reloj,
    RepositorioGarantias,
    RepositorioReservas,
)


class ErrorNoEncontrado(LookupError):
    pass


class ErrorAutorizacion(PermissionError):
    pass


class ErrorConflictoNegocio(ValueError):
    pass


class ErrorPagoRequerido(RuntimeError):
    pass


class BuscarEspaciosDisponibles:
    def __init__(
        self,
        repositorio: RepositorioReservas,
        cache: CacheDisponibilidadPuerto,
        reloj: Reloj,
        emitir=print,
    ):
        self._repositorio = repositorio
        self._cache = cache
        self._reloj = reloj
        self._emitir = emitir

    def ejecutar(self, codigo_nodo: str, franja: FranjaHoraria, silencioso: bool = False) -> dict:
        if not silencioso:
            self._emitir(f"CU7 1. Recibir consulta de disponibilidad por nodo y franja: {codigo_nodo} ({franja.texto_rango()})")
        nodo = self._repositorio.obtener_nodo(codigo_nodo)
        if nodo is None:
            raise ErrorNoEncontrado(f"Espacio o nodo '{codigo_nodo}' no encontrado.")

        ahora = self._reloj.ahora()
        clave = (codigo_nodo, franja.fecha.isoformat(), franja.inicio_texto(), franja.fin_texto())
        if not silencioso:
            self._emitir("CU7 2. Consultar cache de disponibilidad (cache-aside con TTL)")
        en_cache = self._cache.obtener(clave, ahora)
        if en_cache is not None:
            if not silencioso:
                self._emitir("CU7 2a. Cache hit vigente: devolver disponibilidad sin consultar repositorio")
            return {
                "nodo": codigo_nodo,
                "franja": franja.texto_rango(),
                "disponibles": list(en_cache),
                "origen": "cache",
            }

        with self._repositorio.seccion_critica():
            if not silencioso:
                self._emitir("CU7 3. Recorrer subarbol Composite de forma uniforme en repositorio")
            self._repositorio.sincronizar_subarbol_para_consulta(nodo)
            libres = tuple(nodo.buscar_disponibles(franja))

        if not silencioso:
            self._emitir("CU7 4. Guardar en cache y devolver recursos libres")
        self._cache.guardar(clave, libres, ahora)
        return {
            "nodo": codigo_nodo,
            "franja": franja.texto_rango(),
            "disponibles": list(libres),
            "origen": "repositorio",
        }


class CobrarGarantiaCasoUso:
    def __init__(
        self,
        repo_garantias: RepositorioGarantias,
        pasarela: PasarelaPagos,
        emitir=print,
    ):
        self._repo_garantias = repo_garantias
        self._pasarela = pasarela
        self._emitir = emitir

    def ejecutar(self, titular_id: str, id_reserva: str, monto_centavos: int, moneda: str = "USD") -> dict:
        self._emitir(f"PAG 1. Recibir solicitud de cobro de garantia en contexto Pagos: {titular_id}")
        monto = Dinero(monto_centavos, moneda)
        if monto.centavos == 0:
            raise ValueError("El monto de la garantia debe ser mayor que cero.")

        with self._repo_garantias.seccion_critica():
            id_garantia = self._repo_garantias.siguiente_id_garantia()
            self._emitir(f"PAG 2. Validar Dinero ({monto.texto()}) y ejecutar cargo en pasarela")
            recibo = self._pasarela.cobrar(titular_id, monto, id_garantia)
            self._emitir(f"PAG 3. Registrar agregado Garantia {id_garantia} asociado a {id_reserva}")
            garantia = Garantia(
                id_garantia=id_garantia,
                id_reserva=id_reserva,
                titular_id=titular_id,
                monto=monto,
                estado="Cobrada",
            )
            self._repo_garantias.guardar(garantia)

        return {
            "id_garantia": garantia.id_garantia,
            "id_reserva": garantia.id_reserva,
            "titular_id": garantia.titular_id,
            "monto_centavos": garantia.monto.centavos,
            "moneda": garantia.monto.moneda,
            "monto_texto": garantia.monto.texto(),
            "estado": garantia.estado,
            "recibo_pasarela": recibo,
        }


class LiquidarGarantiaPorEventoCasoUso:
    def __init__(
        self,
        repo_garantias: RepositorioGarantias,
        pasarela: PasarelaPagos,
        emitir=print,
    ):
        self._repo_garantias = repo_garantias
        self._pasarela = pasarela
        self._emitir = emitir

    def procesar_evento(self, evento: dict) -> dict:
        id_reserva = evento["id_reserva"]
        resultado = evento["resultado"]
        self._emitir(f"PAG-COLA 1. Consumir resultado '{resultado}' de {id_reserva} desde cola de Pagos")

        with self._repo_garantias.seccion_critica():
            garantia = self._repo_garantias.buscar_por_reserva(id_reserva)
            if garantia is None:
                return {"procesado": False, "motivo": "sin_garantia"}

            if resultado in ("cancelada_a_tiempo", "anulada"):
                reintegrado = garantia.reembolsar()
                self._pasarela.reembolsar(garantia.titular_id, reintegrado, garantia.id_garantia)
                self._repo_garantias.actualizar(garantia)
                self._emitir(
                    f"PAG-COLA 2. Reembolsar garantia {garantia.id_garantia} ({reintegrado.texto()}) en contexto Pagos"
                )
            elif resultado == "no_show":
                garantia.retener()
                self._repo_garantias.actualizar(garantia)
                self._emitir(
                    f"PAG-COLA 2a. Retener garantia {garantia.id_garantia} ({garantia.monto.texto()}) por no-show en contexto Pagos"
                )
            else:
                raise ValueError(f"Resultado de cancelacion desconocido: {resultado}")

            return {
                "procesado": True,
                "id_garantia": garantia.id_garantia,
                "id_reserva": garantia.id_reserva,
                "estado": garantia.estado,
            }


class ReservarEspacioCasoUso:
    def __init__(
        self,
        repositorio: RepositorioReservas,
        repo_garantias: RepositorioGarantias,
        pasarela: PasarelaPagos,
        cola_notificaciones: ColaPublicacion,
        reloj: Reloj,
        emitir=print,
    ):
        self._repositorio = repositorio
        self._repo_garantias = repo_garantias
        self._pasarela = pasarela
        self._cola_notificaciones = cola_notificaciones
        self._reloj = reloj
        self._emitir = emitir

    def ejecutar(
        self,
        solicitante_id: str,
        codigo_recurso: str,
        franja: FranjaHoraria,
        id_garantia_previa: str = "",
        cobrar_garantia_automatica: bool = True,
        notas: str = "",
    ) -> dict:
        self._emitir(f"CU1 1. Recibir solicitud de reserva y validar formato: {solicitante_id} -> {codigo_recurso}")
        ahora = self._reloj.ahora()

        with self._repositorio.seccion_critica():
            nodo = self._repositorio.obtener_nodo(codigo_recurso)
            if nodo is None or not nodo.es_reservable():
                raise ErrorNoEncontrado(f"Recurso reservable '{codigo_recurso}' no existe.")

            solicitante = self._repositorio.obtener_solicitante(solicitante_id)
            if solicitante is None:
                raise ErrorNoEncontrado(f"Solicitante '{solicitante_id}' no registrado.")

            self._emitir("CU1 2. Validar solicitante, suspension y horario de sede")
            if solicitante.esta_suspendido(ahora):
                raise ErrorConflictoNegocio("Solicitante suspendido por acumulacion de no-shows.")
            nodo.sede.validar_horario(franja)
            nodo.regla_bloque.validar(franja)

            for hoja in nodo.obtener_recursos_hoja():
                self._repositorio.sincronizar_calendario(hoja.calendario)

            self._emitir("CU1 3. Verificar disponibilidad, prioridad y tope diario en agregado")
            if isinstance(nodo, CanchaDivisible):
                if not nodo.esta_libre(franja):
                    raise ErrorConflictoNegocio(
                        f"Cancha completa {nodo.codigo} requiere ambas mitades libres; no se reservo ninguna."
                    )
                try:
                    nodo.mitad_a.validar_previo(solicitante, franja, ahora, permitir_prioridad=False)
                    nodo.mitad_b.validar_previo(solicitante, franja, ahora, permitir_prioridad=False)
                except ValueError as err:
                    raise ErrorConflictoNegocio(str(err)) from err
            elif isinstance(nodo, RecursoReservable):
                try:
                    nodo.validar_previo(
                        solicitante,
                        franja,
                        ahora,
                        permitir_prioridad=(nodo.categoria in ("cancha", "media_cancha")),
                    )
                except ValueError as err:
                    raise ErrorConflictoNegocio(str(err)) from err

            id_base = self._repositorio.siguiente_id_reserva()
            id_garantia_final = ""
            if solicitante.requiere_garantia_en(nodo.requiere_garantia_regular()):
                self._emitir("CU1 4. Gestionar garantia cuando aplica (estudiante en cancha)")
                reglas = ConfiguracionReglas.obtener_instancia()
                with self._repo_garantias.seccion_critica():
                    if id_garantia_previa:
                        existente = self._repo_garantias.buscar_por_id(id_garantia_previa)
                        if existente is None or existente.estado != "Cobrada":
                            raise ErrorPagoRequerido("Garantia previa inexistente o no valida.")
                        existente.id_reserva = id_base if not isinstance(nodo, CanchaDivisible) else f"{id_base}-A"
                        self._repo_garantias.actualizar(existente)
                        id_garantia_final = existente.id_garantia
                    elif cobrar_garantia_automatica:
                        id_gar = self._repo_garantias.siguiente_id_garantia()
                        id_res_gar = id_base if not isinstance(nodo, CanchaDivisible) else f"{id_base}-A"
                        self._pasarela.cobrar(solicitante.codigo, reglas.garantia_cancha, id_gar)
                        nueva_gar = Garantia(
                            id_garantia=id_gar,
                            id_reserva=id_res_gar,
                            titular_id=solicitante.codigo,
                            monto=reglas.garantia_cancha,
                            estado="Cobrada",
                        )
                        self._repo_garantias.guardar(nueva_gar)
                        id_garantia_final = id_gar
                    else:
                        raise ErrorPagoRequerido("Se requiere garantia de USD 5.00 para reservar cancha.")
            else:
                self._emitir("CU1 4a. Reserva exenta de garantia financiera")

            self._emitir("CU1 5. Confirmar en repositorio primario y emitir evento ocupada")
            creadas, desplazadas = nodo.reservar(
                id_reserva=id_base,
                solicitante=solicitante,
                franja=franja,
                ahora=ahora,
                id_garantia=id_garantia_final,
                notas=notas,
            )
            for des in desplazadas:
                self._repositorio.actualizar_reserva(des)
            for res in creadas:
                self._repositorio.guardar_reserva(res)

        self._emitir("CU1 6. Publicar confirmacion en cola de notificaciones")
        for des in desplazadas:
            self._cola_notificaciones.publicar(
                {
                    "destinatario_id": des.solicitante_id,
                    "sede": des.sede_codigo,
                    "mensaje": f"Reserva {des.id} Anulada por prioridad de equipo oficial en {des.recurso_id}.",
                }
            )
        principal = creadas[0]
        self._cola_notificaciones.publicar(
            {
                "destinatario_id": principal.solicitante_id,
                "sede": principal.sede_codigo,
                "mensaje": f"Reserva {id_base} Confirmada en {codigo_recurso} ({franja.texto_rango()}).",
            }
        )

        return {
            "id": principal.id if len(creadas) == 1 else id_base,
            "subreservas": [r.id for r in creadas],
            "solicitante": solicitante.codigo,
            "recurso": codigo_recurso,
            "sede": nodo.sede.codigo,
            "fecha": franja.fecha.isoformat(),
            "inicio": franja.inicio_texto(),
            "fin": franja.fin_texto(),
            "duracion_min": franja.duracion_min(),
            "hora": franja.inicio.hour,
            "estado": "Confirmada",
            "id_garantia": id_garantia_final,
        }


class CancelarReservaCasoUso:
    def __init__(
        self,
        repositorio: RepositorioReservas,
        cola_notificaciones: ColaPublicacion,
        cola_pagos: ColaPublicacion,
        reloj: Reloj,
        emitir=print,
    ):
        self._repositorio = repositorio
        self._cola_notificaciones = cola_notificaciones
        self._cola_pagos = cola_pagos
        self._reloj = reloj
        self._emitir = emitir

    def ejecutar(self, id_reserva: str, actor_id: str, motivo: str = "") -> dict:
        self._emitir(f"CU2 1. Recibir solicitud de cancelacion y localizar reserva: {id_reserva}")
        ahora = self._reloj.ahora()

        with self._repositorio.seccion_critica():
            existente = self._repositorio.buscar_por_id(id_reserva)
            if existente is None:
                raise ErrorNoEncontrado(f"Reserva '{id_reserva}' no encontrada.")

            es_admin = self._repositorio.es_administrador(actor_id)
            self._emitir("CU2 2. Validar autorizacion y estado Confirmada")
            if not es_admin and existente.solicitante_id != actor_id:
                raise ErrorAutorizacion("No puede cancelar una reserva ajena.")
            if existente.estado != "Confirmada":
                raise ErrorConflictoNegocio(f"Reserva {id_reserva} ya se encuentra en estado definitivo {existente.estado}.")
            if es_admin and not motivo.strip():
                raise ValueError("La anulacion administrativa requiere motivo.")

            recurso = self._repositorio.obtener_nodo(existente.recurso_id)
            self._repositorio.sincronizar_calendario(recurso.calendario)

            self._emitir("CU2 3. Evaluar politica de cancelacion con reloj actual")
            actualizada, libero = recurso.calendario.cancelar_reserva(
                id_reserva=id_reserva,
                actor_id=actor_id,
                es_admin=es_admin,
                ahora=ahora,
                motivo=motivo,
            )

            if actualizada.estado == "NoShow":
                solicitante = self._repositorio.obtener_solicitante(actualizada.solicitante_id)
                solicitante.registrar_no_show(actualizada.id, ahora)
                conteo = solicitante.contar_no_shows(ahora.year, ahora.month)
                self._emitir(f"CU2 3a. Cancelacion tardia: registrar NoShow (eventos del mes: {conteo})")
                resultado_pagos = "no_show"
            elif actualizada.estado == "Anulada":
                self._emitir("CU2 3b. Anulacion administrativa sin penalidad")
                resultado_pagos = "anulada"
            else:
                self._emitir("CU2 3c. Cancelacion a tiempo sin penalidad")
                resultado_pagos = "cancelada_a_tiempo"

            self._emitir("CU2 4. Persistir estado y emitir evento liberada si libero franja")
            self._repositorio.actualizar_reserva(actualizada)

        self._emitir("CU2 5. Publicar resultado en cola de notificaciones y cola de Pagos")
        self._cola_notificaciones.publicar(
            {
                "destinatario_id": actualizada.solicitante_id,
                "sede": actualizada.sede_codigo,
                "mensaje": f"Reserva {actualizada.id} paso a estado {actualizada.estado} en {actualizada.recurso_id}.",
            }
        )
        self._cola_pagos.publicar(
            {
                "id_reserva": actualizada.id,
                "resultado": resultado_pagos,
            }
        )

        return {
            "id": actualizada.id,
            "recurso": actualizada.recurso_id,
            "solicitante": actualizada.solicitante_id,
            "estado": actualizada.estado,
            "libero_franja": libero,
            "resultado_pagos": resultado_pagos,
        }


class UnirseListaEsperaCasoUso:
    def __init__(
        self,
        repositorio: RepositorioReservas,
        lista_espera: ListaDeEspera,
        reloj: Reloj,
        emitir=print,
    ):
        self._repositorio = repositorio
        self._lista_espera = lista_espera
        self._reloj = reloj
        self._emitir = emitir

    def ejecutar(self, solicitante_id: str, codigo_recurso: str, franja: FranjaHoraria) -> dict:
        self._emitir(f"CU8 1. Solicitar inscripcion en lista de espera: {solicitante_id} -> {codigo_recurso}")
        ahora = self._reloj.ahora()

        with self._repositorio.seccion_critica():
            nodo = self._repositorio.obtener_nodo(codigo_recurso)
            if nodo is None or not isinstance(nodo, RecursoReservable):
                raise ErrorNoEncontrado(f"Recurso individual '{codigo_recurso}' no encontrado para lista de espera.")
            solicitante = self._repositorio.obtener_solicitante(solicitante_id)
            if solicitante is None:
                raise ErrorNoEncontrado(f"Solicitante '{solicitante_id}' no registrado.")

            self._emitir("CU8 2. Validar solicitante no suspendido y franja ocupada")
            if solicitante.esta_suspendido(ahora):
                raise ErrorConflictoNegocio("Solicitante suspendido no puede unirse a lista de espera.")
            nodo.sede.validar_horario(franja)
            nodo.regla_bloque.validar(franja)
            self._repositorio.sincronizar_calendario(nodo.calendario)

            libre_ahora = nodo.esta_libre(franja)
            self._emitir("CU8 3. Agregar solicitante al final de la cola FIFO de esa franja")
            try:
                posicion = self._lista_espera.unirse(solicitante.codigo, codigo_recurso, franja, libre_ahora)
            except ValueError as err:
                raise ErrorConflictoNegocio(str(err)) from err

        self._emitir(f"CU8 4. Confirmar posicion {posicion} en lista de espera")
        return {
            "solicitante": solicitante_id,
            "recurso": codigo_recurso,
            "franja": franja.texto_rango(),
            "posicion": posicion,
        }


class AceptarOfertaEsperaCasoUso:
    def __init__(
        self,
        repositorio: RepositorioReservas,
        repo_garantias: RepositorioGarantias,
        pasarela: PasarelaPagos,
        lista_espera: ListaDeEspera,
        cola_notificaciones: ColaPublicacion,
        reloj: Reloj,
        emitir=print,
    ):
        self._repositorio = repositorio
        self._repo_garantias = repo_garantias
        self._pasarela = pasarela
        self._lista_espera = lista_espera
        self._cola_notificaciones = cola_notificaciones
        self._reloj = reloj
        self._emitir = emitir

    def ejecutar(self, solicitante_id: str, codigo_recurso: str, franja: FranjaHoraria) -> dict:
        self._emitir(f"CU9 1. Solicitar aceptacion de oferta activa: {solicitante_id} en {codigo_recurso}")
        ahora = self._reloj.ahora()

        with self._repositorio.seccion_critica():
            nodo = self._repositorio.obtener_nodo(codigo_recurso)
            if nodo is None or not isinstance(nodo, RecursoReservable):
                raise ErrorNoEncontrado(f"Recurso '{codigo_recurso}' no encontrado.")
            solicitante = self._repositorio.obtener_solicitante(solicitante_id)
            if solicitante is None:
                raise ErrorNoEncontrado(f"Solicitante '{solicitante_id}' no registrado.")

            self._repositorio.sincronizar_calendario(nodo.calendario)
            self._emitir("CU9 2. Verificar titularidad y vigencia de 15 minutos con reloj")
            try:
                oferta = self._lista_espera.consumir_oferta_para_aceptar(solicitante_id, codigo_recurso, franja)
            except ValueError as err:
                raise ErrorConflictoNegocio(str(err)) from err

            self._emitir("CU9 3. Marcar oferta Aceptada antes de ocupar calendario")
            id_res = self._repositorio.siguiente_id_reserva()
            id_gar = ""
            try:
                if solicitante.requiere_garantia_en(nodo.requiere_garantia_regular()):
                    reglas = ConfiguracionReglas.obtener_instancia()
                    with self._repo_garantias.seccion_critica():
                        id_gar = self._repo_garantias.siguiente_id_garantia()
                        self._pasarela.cobrar(solicitante.codigo, reglas.garantia_cancha, id_gar)
                        self._repo_garantias.guardar(
                            Garantia(id_gar, id_res, solicitante.codigo, reglas.garantia_cancha, "Cobrada")
                        )

                self._emitir("CU9 4. Confirmar reserva en agregado y emitir evento ocupada")
                creadas, _ = nodo.reservar(
                    id_reserva=id_res,
                    solicitante=solicitante,
                    franja=franja,
                    ahora=ahora,
                    id_garantia=id_gar,
                )
                self._repositorio.guardar_reserva(creadas[0])
            except Exception:
                self._lista_espera.restaurar_oferta_si_falla(oferta)
                raise

        self._emitir("CU9 5. Publicar confirmacion en cola de notificaciones")
        self._cola_notificaciones.publicar(
            {
                "destinatario_id": solicitante_id,
                "sede": nodo.sede.codigo,
                "mensaje": f"Oferta {oferta.id_oferta} aceptada: reserva {id_res} Confirmada en {codigo_recurso} ({franja.texto_rango()}).",
            }
        )
        return {
            "id": id_res,
            "id_oferta": oferta.id_oferta,
            "solicitante": solicitante_id,
            "recurso": codigo_recurso,
            "franja": franja.texto_rango(),
            "estado": "Confirmada",
            "id_garantia": id_gar,
        }


class ConsultarReservaCasoUso:
    def __init__(self, repositorio: RepositorioReservas):
        self._repositorio = repositorio

    def ejecutar(self, id_reserva: str) -> dict:
        with self._repositorio.seccion_critica():
            resumen = self._repositorio.buscar_por_id(id_reserva)
            if resumen is None:
                raise ErrorNoEncontrado(f"Reserva '{id_reserva}' no encontrada.")
            return {
                "id": resumen.id,
                "solicitante": resumen.solicitante_id,
                "recurso": resumen.recurso_id,
                "sede": resumen.sede_codigo,
                "fecha": resumen.franja.fecha.isoformat(),
                "inicio": resumen.franja.inicio_texto(),
                "fin": resumen.franja.fin_texto(),
                "duracion_min": resumen.franja.duracion_min(),
                "hora": resumen.franja.inicio.hour,
                "estado": resumen.estado,
                "id_garantia": resumen.id_garantia,
            }
