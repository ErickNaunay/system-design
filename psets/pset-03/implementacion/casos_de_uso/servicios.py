from typing import Dict, List, Optional
import uuid

from dominio.entidades import Bloqueo, BuilderReservaRecurrente, Reserva, Solicitante
from dominio.espacios import CanchaDivisible, ContenedorEspacio, RecursoReservable
from dominio.excepciones import RecursoNoEncontradoError, ReglaNegocioError
from dominio.pagos import Garantia
from dominio.reglas import ConfiguracionReglas, PrioridadEquiposOficiales, PrioridadGeneral
from dominio.value_objects import EstadoReserva, FranjaHoraria

from .puertos import (
    ICacheDisponibilidad,
    IColaMensajes,
    IPasarelaPagos,
    IReloj,
    IRepositorioGarantias,
    IRepositorioReservas,
    SedeFactory,
)


class ServiciosReservaU:
    """
    Orquestador de Casos de Uso sin estado (reemplaza a la antigua ReservaFacade).
    No almacena datos de sesión ni reservas en self; todo reside en puertos compartidos.
    """
    def __init__(
        self,
        arbol_espacios: ContenedorEspacio,
        sedes: Dict[str, SedeFactory],
        repo_reservas: IRepositorioReservas,
        repo_garantias: IRepositorioGarantias,
        pasarela: IPasarelaPagos,
        cola: IColaMensajes,
        cache: ICacheDisponibilidad,
        reloj: IReloj,
    ):
        self.arbol_espacios = arbol_espacios
        self.sedes = sedes
        self.repo_reservas = repo_reservas
        self.repo_garantias = repo_garantias
        self.pasarela = pasarela
        self.cola = cola
        self.cache = cache
        self.reloj = reloj

    def _suscribir_observadores(self, calendario) -> None:
        # Observer: invalida caché automáticamente después de 'ocupada' o 'liberada'
        calendario.suscribir("ocupada", lambda ev, rec_id, fr: self.cache.invalidar_recurso(rec_id))
        calendario.suscribir("liberada", lambda ev, rec_id, fr: self.cache.invalidar_recurso(rec_id))

    def _cargar_calendario(self, recurso_id: str):
        cal = self.repo_reservas.obtener_calendario(recurso_id)
        self._suscribir_observadores(cal)
        return cal

    def _obtener_solicitante_o_error(self, solicitante_id: str) -> Solicitante:
        sol = self.repo_reservas.obtener_solicitante(solicitante_id)
        if sol is None:
            raise RecursoNoEncontradoError(f"Solicitante '{solicitante_id}' no registrado.")
        return sol

    # CU-03: Buscar espacios disponibles (Cache-aside + Composite)
    def buscar_disponibilidad(self, nodo_id: str, franja: FranjaHoraria) -> dict:
        clave_cache = f"disp:{nodo_id}:{franja.fecha.isoformat()}:{franja.inicio.strftime('%H:%M')}:{franja.duracion_min}"
        en_cache = self.cache.obtener(clave_cache)
        if en_cache is not None:
            return {"origen": "CACHE", "disponibles": en_cache}

        nodo = self.arbol_espacios.buscar_nodo(nodo_id)
        if nodo is None:
            raise RecursoNoEncontradoError(f"Nodo '{nodo_id}' no encontrado en la jerarquía.")

        calendarios = self.repo_reservas.obtener_todos_calendarios()
        libres = nodo.buscar_disponibles(franja, calendarios)
        datos = [{"id": r.nodo_id, "nombre": r.nombre, "tipo": r.tipo_recurso, "sede": r.sede} for r in libres]
        self.cache.guardar(clave_cache, datos, ttl_segundos=60)
        return {"origen": "REPOSITORIO", "disponibles": datos}

    # CU-01: Reservar espacio / cancha (con garantía e idempotencia en pasarela)
    def reservar(
        self,
        recurso_id: str,
        solicitante_id: str,
        franja: FranjaHoraria,
        idempotency_key: Optional[str] = None,
    ) -> Reserva:
        ahora = self.reloj.ahora()
        solicitante = self._obtener_solicitante_o_error(solicitante_id)
        if solicitante.esta_suspendido(ahora):
            raise ReglaNegocioError(f"El solicitante '{solicitante_id}' está suspendido.")

        nodo = self.arbol_espacios.buscar_nodo(recurso_id)
        if not isinstance(nodo, RecursoReservable):
            raise RecursoNoEncontradoError(f"Recurso reservable '{recurso_id}' no encontrado.")

        franja.validar_para_tipo_recurso(nodo.tipo_recurso)
        sede_factory = self.sedes[nodo.sede]
        if not sede_factory.crear_validador().es_valido(franja):
            raise ReglaNegocioError(f"Franja fuera del horario operativo de la sede {nodo.sede}.")

        regla_prio = (
            PrioridadEquiposOficiales()
            if franja.inicio.hour < ConfiguracionReglas().hora_limite_prioridad
            else PrioridadGeneral()
        )
        if not regla_prio.puede_reservar(solicitante.tipo, franja.inicio_dt, ahora):
            raise ReglaNegocioError("La solicitud excede la ventana de anticipación permitida para su rol.")

        # Nunca lee caché para decidir confirmación: consulta directo al repositorio autoritativo
        ids_cal = nodo.ids_calendarios_requeridos
        calendarios = [self._cargar_calendario(cid) for cid in ids_cal]
        for cal in calendarios:
            cal.validar_puede_reservar(solicitante, franja)

        reserva_id = f"res-{uuid.uuid4().hex[:8]}"
        if nodo.requiere_garantia(solicitante.tipo):
            monto = ConfiguracionReglas().monto_garantia_cancha
            clave_pago = idempotency_key or f"auto-{reserva_id}"
            tx_id = self.pasarela.cobrar(solicitante.solicitante_id, monto, clave_pago)
            garantia = Garantia(
                garantia_id=f"gar-{uuid.uuid4().hex[:8]}",
                reserva_id=reserva_id,
                pagador_id=solicitante.solicitante_id,
                monto=monto,
                transaccion_pasarela_id=tx_id,
            )
            self.repo_garantias.guardar_garantia(garantia)

        # Si es CanchaDivisible completa, reserva ambas mitades atómicamente
        if isinstance(nodo, CanchaDivisible):
            r_a, desp_a = calendarios[0].reservar(
                solicitante, franja, nodo.sede, reserva_id=reserva_id, grupo_cancha_id=nodo.nodo_id
            )
            _, desp_b = calendarios[1].reservar(
                solicitante, franja, nodo.sede, reserva_id=f"{reserva_id}-b", grupo_cancha_id=nodo.nodo_id
            )
            self.repo_reservas.guardar_calendario(calendarios[0])
            self.repo_reservas.guardar_calendario(calendarios[1])
            self.cache.invalidar_recurso(nodo.nodo_id)
            reserva_principal = r_a
            desplazados = [d for d in (desp_a, desp_b) if d]
        else:
            reserva_principal, desp = calendarios[0].reservar(
                solicitante, franja, nodo.sede, reserva_id=reserva_id
            )
            self.repo_reservas.guardar_calendario(calendarios[0])
            desplazados = [desp] if desp else []

        for d_id in desplazados:
            desp_sol = self.repo_reservas.obtener_solicitante(d_id)
            if desp_sol:
                self.cola.publicar(
                    "notificaciones",
                    {"sede": nodo.sede, "destinatario": desp_sol.contacto, "mensaje": "La franja en espera ya no está disponible."},
                )

        self.cola.publicar(
            "notificaciones",
            {
                "sede": nodo.sede,
                "destinatario": solicitante.contacto,
                "mensaje": f"Reserva {reserva_principal.reserva_id} CONFIRMADA en {nodo.nombre} ({franja.fecha} {franja.inicio.strftime('%H:%M')}).",
            },
        )
        return reserva_principal

    # CU-06: Reservar recurrente (Todo o nada)
    def reservar_recurrente(self, builder: BuilderReservaRecurrente) -> List[Reserva]:
        ahora = self.reloj.ahora()
        req, franjas = builder.build()
        solicitante = self._obtener_solicitante_o_error(req.solicitante_id)
        if solicitante.esta_suspendido(ahora):
            raise ReglaNegocioError("El capitán está suspendido.")

        nodo = self.arbol_espacios.buscar_nodo(req.recurso_id)
        if not isinstance(nodo, RecursoReservable):
            raise RecursoNoEncontradoError("Recurso no encontrado.")

        cal = self._cargar_calendario(nodo.nodo_id)
        for f in franjas:
            cal.validar_puede_reservar(solicitante, f)

        creadas: List[Reserva] = []
        for f in franjas:
            res, _ = cal.reservar(solicitante, f, nodo.sede)
            req.reservas_ids.append(res.reserva_id)
            creadas.append(res)

        self.repo_reservas.guardar_calendario(cal)
        self.cola.publicar(
            "notificaciones",
            {
                "sede": nodo.sede,
                "destinatario": solicitante.contacto,
                "mensaje": f"Reserva recurrente de {req.semanas} semanas confirmada en {nodo.nombre}.",
            },
        )
        return creadas

    # CU-02: Cancelar una reserva
    def cancelar(self, reserva_id: str, es_admin: bool = False) -> dict:
        ahora = self.reloj.ahora()
        reserva = self.repo_reservas.buscar_reserva(reserva_id)
        if reserva is None:
            raise RecursoNoEncontradoError(f"Reserva '{reserva_id}' no encontrada.")

        solicitante = self._obtener_solicitante_o_error(reserva.solicitante_id)
        cal = self._cargar_calendario(reserva.recurso_id)
        reserva_act, oferta = cal.cancelar(reserva_id, solicitante, ahora, es_admin=es_admin)

        self.repo_reservas.guardar_calendario(cal)
        self.repo_reservas.guardar_solicitante(solicitante)
        if reserva_act.grupo_cancha_id:
            self.cache.invalidar_recurso(reserva_act.grupo_cancha_id)

        # Publica evento hacia el contexto de Pagos (nunca escribe directo en Garantia)
        self.cola.publicar(
            "pagos",
            {"reserva_id": reserva_act.reserva_id, "estado_final": reserva_act.estado.value},
        )

        # Si hay alguien en lista de espera, notifica la oferta de 15 minutos
        if oferta is not None:
            candidato = self.repo_reservas.obtener_solicitante(oferta.solicitante_id)
            if candidato:
                self.cola.publicar(
                    "notificaciones",
                    {
                        "sede": reserva_act.sede,
                        "destinatario": candidato.contacto,
                        "mensaje": f"Oferta {oferta.oferta_id}: franja liberada en {reserva_act.recurso_id}. Tienes 15 min para aceptar.",
                    },
                )

        self.cola.publicar(
            "notificaciones",
            {
                "sede": reserva_act.sede,
                "destinatario": solicitante.contacto,
                "mensaje": f"Reserva {reserva_act.reserva_id} finalizada como {reserva_act.estado.value}.",
            },
        )
        return {
            "reserva_id": reserva_act.reserva_id,
            "estado": reserva_act.estado.value,
            "oferta_id": oferta.oferta_id if oferta else None,
        }

    # CU-04: Unirse a la lista de espera
    def unirse_lista_espera(self, recurso_id: str, solicitante_id: str, franja: FranjaHoraria) -> dict:
        solicitante = self._obtener_solicitante_o_error(solicitante_id)
        cal = self._cargar_calendario(recurso_id)
        posicion = cal.unir_lista_espera(solicitante, franja)
        self.repo_reservas.guardar_calendario(cal)
        return {"recurso_id": recurso_id, "solicitante_id": solicitante_id, "posicion": posicion}

    # CU-05: Aceptar oferta de lista de espera
    def aceptar_oferta(self, recurso_id: str, oferta_id: str, solicitante_id: str) -> Reserva:
        ahora = self.reloj.ahora()
        solicitante = self._obtener_solicitante_o_error(solicitante_id)
        nodo = self.arbol_espacios.buscar_nodo(recurso_id)
        if not isinstance(nodo, RecursoReservable):
            raise RecursoNoEncontradoError("Recurso no encontrado.")

        cal = self._cargar_calendario(recurso_id)
        nuevas = cal.procesar_expiraciones_ofertas(ahora)
        for nof in nuevas:
            cand = self.repo_reservas.obtener_solicitante(nof.solicitante_id)
            if cand:
                self.cola.publicar(
                    "notificaciones",
                    {
                        "sede": nodo.sede,
                        "destinatario": cand.contacto,
                        "mensaje": f"Oferta {nof.oferta_id}: turno asignado por expiración previa (15 min).",
                    },
                )

        reserva = cal.aceptar_oferta(oferta_id, solicitante, nodo.sede, ahora)
        self.repo_reservas.guardar_calendario(cal)
        self.cola.publicar(
            "notificaciones",
            {
                "sede": nodo.sede,
                "destinatario": solicitante.contacto,
                "mensaje": f"Oferta {oferta_id} aceptada: reserva {reserva.reserva_id} CONFIRMADA.",
            },
        )
        return reserva

    def avanzar_expiraciones(self, recurso_id: str) -> List[str]:
        ahora = self.reloj.ahora()
        nodo = self.arbol_espacios.buscar_nodo(recurso_id)
        sede = nodo.sede if nodo else "Norte"
        cal = self._cargar_calendario(recurso_id)
        nuevas = cal.procesar_expiraciones_ofertas(ahora)
        self.repo_reservas.guardar_calendario(cal)
        ids = []
        for nof in nuevas:
            ids.append(nof.oferta_id)
            cand = self.repo_reservas.obtener_solicitante(nof.solicitante_id)
            if cand:
                self.cola.publicar(
                    "notificaciones",
                    {
                        "sede": sede,
                        "destinatario": cand.contacto,
                        "mensaje": f"Oferta {nof.oferta_id}: turno asignado tras expiración de 15 min.",
                    },
                )
        return ids

    # Consumidor del Contexto de Pagos (vía ColaPagos)
    def procesar_evento_pago(self, reserva_id: str, estado_final: str) -> Optional[Garantia]:
        garantia = self.repo_garantias.buscar_por_reserva(reserva_id)
        if garantia is None:
            return None
        if estado_final in (EstadoReserva.CANCELADA.value, EstadoReserva.ANULADA.value):
            self.pasarela.reembolsar(garantia.transaccion_pasarela_id, garantia.monto)
            garantia.reembolsar()
        elif estado_final == EstadoReserva.NO_SHOW.value:
            garantia.retener()
        self.repo_garantias.guardar_garantia(garantia)
        return garantia

    def consultar_reserva(self, reserva_id: str) -> Reserva:
        res = self.repo_reservas.buscar_reserva(reserva_id)
        if res is None:
            raise RecursoNoEncontradoError(f"Reserva '{reserva_id}' no encontrada.")
        return res