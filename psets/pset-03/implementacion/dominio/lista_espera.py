from dataclasses import dataclass
from datetime import datetime, timedelta

from dominio.politicas import ConfiguracionReglas
from dominio.reservas import ObservadorCalendario
from dominio.valores import FranjaHoraria


@dataclass(frozen=True)
class AvisoListaEspera:
    destinatario_id: str
    recurso_id: str
    franja: FranjaHoraria
    tipo: str
    mensaje: str


class OfertaEspera:
    ESTADOS_TERMINALES = ("Aceptada", "Vencida", "CerradaPorOcupacion")

    def __init__(
        self,
        id_oferta: str,
        recurso_id: str,
        franja: FranjaHoraria,
        solicitante_id: str,
        creada_en: datetime,
        minutos_plazo: int = 15,
    ):
        self.id_oferta = id_oferta
        self.recurso_id = recurso_id
        self.franja = franja
        self.solicitante_id = solicitante_id
        self.creada_en = creada_en
        self.vence_en = creada_en + timedelta(minutes=minutos_plazo)
        self.estado = "Activa"

    def esta_vencida(self, ahora: datetime) -> bool:
        return ahora >= self.vence_en

    def aceptar(self, ahora: datetime) -> None:
        if self.estado != "Activa":
            raise ValueError(f"Oferta {self.id_oferta} en estado definitivo {self.estado}.")
        if self.esta_vencida(ahora):
            raise ValueError("La oferta de 15 minutos ya vencio.")
        self.estado = "Aceptada"

    def vencer(self, ahora: datetime) -> None:
        if self.estado != "Activa":
            raise ValueError(f"Oferta {self.id_oferta} en estado definitivo {self.estado}.")
        if not self.esta_vencida(ahora):
            raise ValueError("Aun no han transcurrido los 15 minutos de la oferta.")
        self.estado = "Vencida"

    def cerrar_por_ocupacion(self) -> None:
        if self.estado != "Activa":
            raise ValueError(f"Oferta {self.id_oferta} en estado definitivo {self.estado}.")
        self.estado = "CerradaPorOcupacion"


class ListaDeEspera(ObservadorCalendario):
    def __init__(self, obtener_ahora, publicar_aviso=None, validar_elegibilidad=None):
        self._obtener_ahora = obtener_ahora
        self._publicar_aviso = publicar_aviso
        self._validar_elegibilidad = validar_elegibilidad
        self._filas = {}
        self._ofertas_activas = {}
        self._historial_ofertas = []
        self._avisos_emitidos = []
        self._secuencia = 0

    def _emitir_aviso(self, aviso: AvisoListaEspera) -> None:
        self._avisos_emitidos.append(aviso)
        if self._publicar_aviso is not None:
            self._publicar_aviso(aviso)

    def tiene_oferta_activa(self, recurso_id: str, franja: FranjaHoraria) -> bool:
        return (recurso_id, franja) in self._ofertas_activas

    def oferta_activa_de(self, recurso_id: str, franja: FranjaHoraria):
        oferta = self._ofertas_activas.get((recurso_id, franja))
        if oferta is None:
            return None
        return (oferta.id_oferta, oferta.solicitante_id, oferta.vence_en, oferta.estado)

    def cola_de(self, recurso_id: str, franja: FranjaHoraria) -> tuple:
        return tuple(self._filas.get((recurso_id, franja), ()))

    def unirse(self, solicitante_id: str, recurso_id: str, franja: FranjaHoraria, franja_libre_sin_oferta: bool) -> int:
        clave = (recurso_id, franja)
        if franja_libre_sin_oferta and clave not in self._ofertas_activas:
            raise ValueError("La franja esta libre actualmente; reserve directamente.")
        fila = self._filas.setdefault(clave, [])
        if solicitante_id in fila:
            raise ValueError("El solicitante ya esta inscrito en la lista de espera de esa franja.")
        if clave in self._ofertas_activas and self._ofertas_activas[clave].solicitante_id == solicitante_id:
            raise ValueError("El solicitante ya posee la oferta activa para esa franja.")
        fila.append(solicitante_id)
        return len(fila)

    def al_liberarse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        clave = (recurso_id, franja)
        if clave not in self._ofertas_activas:
            self._ofrecer_al_siguiente(recurso_id, franja)

    def al_ocuparse(self, recurso_id: str, franja: FranjaHoraria) -> None:
        for (rec, franja_of), oferta in list(self._ofertas_activas.items()):
            if rec == recurso_id and franja_of.solapa(franja):
                oferta.cerrar_por_ocupacion()
                del self._ofertas_activas[(rec, franja_of)]
                self._emitir_aviso(
                    AvisoListaEspera(
                        destinatario_id=oferta.solicitante_id,
                        recurso_id=recurso_id,
                        franja=franja_of,
                        tipo="ya_no_disponible",
                        mensaje=f"La franja {recurso_id} {franja_of.texto_rango()} ya no está disponible.",
                    )
                )

    def _ofrecer_al_siguiente(self, recurso_id: str, franja: FranjaHoraria) -> None:
        clave = (recurso_id, franja)
        fila = self._filas.get(clave, [])
        reglas = ConfiguracionReglas.obtener_instancia()
        ahora = self._obtener_ahora()

        while fila:
            candidato_id = fila.pop(0)
            if self._validar_elegibilidad is not None and not self._validar_elegibilidad(candidato_id, recurso_id, franja, ahora):
                self._emitir_aviso(
                    AvisoListaEspera(
                        destinatario_id=candidato_id,
                        recurso_id=recurso_id,
                        franja=franja,
                        tipo="no_elegible",
                        mensaje=f"No puedes tomar {recurso_id} {franja.texto_rango()}: limite o suspension vigente.",
                    )
                )
                continue

            self._secuencia += 1
            oferta = OfertaEspera(
                id_oferta=f"OF-{self._secuencia}",
                recurso_id=recurso_id,
                franja=franja,
                solicitante_id=candidato_id,
                creada_en=ahora,
                minutos_plazo=reglas.minutos_oferta,
            )
            self._ofertas_activas[clave] = oferta
            self._historial_ofertas.append(oferta)
            self._emitir_aviso(
                AvisoListaEspera(
                    destinatario_id=candidato_id,
                    recurso_id=recurso_id,
                    franja=franja,
                    tipo="oferta_activa",
                    mensaje=f"Oferta {oferta.id_oferta}: tienes {reglas.minutos_oferta} minutos para aceptar {recurso_id} {franja.texto_rango()}.",
                )
            )
            break

    def revisar_vencimientos(self) -> list:
        ahora = self._obtener_ahora()
        vencidas = []
        for clave, oferta in list(self._ofertas_activas.items()):
            if oferta.esta_vencida(ahora):
                oferta.vencer(ahora)
                del self._ofertas_activas[clave]
                vencidas.append(oferta.id_oferta)
                self._emitir_aviso(
                    AvisoListaEspera(
                        destinatario_id=oferta.solicitante_id,
                        recurso_id=oferta.recurso_id,
                        franja=oferta.franja,
                        tipo="oferta_vencida",
                        mensaje=f"Vencio tu oferta {oferta.id_oferta} de {oferta.recurso_id} {oferta.franja.texto_rango()}.",
                    )
                )
                self._ofrecer_al_siguiente(oferta.recurso_id, oferta.franja)
        return vencidas

    def consumir_oferta_para_aceptar(self, solicitante_id: str, recurso_id: str, franja: FranjaHoraria) -> OfertaEspera:
        ahora = self._obtener_ahora()
        clave = (recurso_id, franja)
        if clave not in self._ofertas_activas:
            raise ValueError("No existe una oferta activa para esa franja.")
        oferta = self._ofertas_activas[clave]
        if oferta.solicitante_id != solicitante_id:
            raise ValueError("No tienes una oferta activa para esa franja.")
        if oferta.esta_vencida(ahora):
            self.revisar_vencimientos()
            raise TimeoutError("La oferta de 15 minutos vencio.")

        oferta.aceptar(ahora)
        del self._ofertas_activas[clave]
        return oferta

    def restaurar_oferta_si_falla(self, oferta: OfertaEspera) -> None:
        oferta.estado = "Activa"
        self._ofertas_activas[(oferta.recurso_id, oferta.franja)] = oferta

    def avisos_emitidos(self) -> tuple:
        return tuple(self._avisos_emitidos)

    def historial_ofertas_inmutable(self) -> tuple:
        return tuple(
            (o.id_oferta, o.recurso_id, o.franja, o.solicitante_id, o.estado)
            for o in self._historial_ofertas
        )
