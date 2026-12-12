from abc import ABC, abstractmethod
from datetime import datetime, time, timedelta

from casos_de_uso.puertos import Notificador, PasarelaPagos, Reloj
from dominio.valores import Dinero, ReglaSede


class RelojSimulado(Reloj):
    def __init__(self, instante_inicial: datetime):
        self._actual = instante_inicial

    def ahora(self) -> datetime:
        return self._actual

    def avanzar_minutos(self, minutos: int) -> datetime:
        self._actual = self._actual + timedelta(minutes=minutos)
        return self._actual

    def avanzar_segundos(self, segundos: int) -> datetime:
        self._actual = self._actual + timedelta(seconds=segundos)
        return self._actual

    def fijar(self, nuevo_instante: datetime) -> None:
        self._actual = nuevo_instante


class NotificadorSedeBase(Notificador):
    def __init__(self, sede: str, canal: str, emitir=print):
        self.sede = sede
        self.canal = canal
        self.caido = False
        self.destinatarios_con_fallo = set()
        self.entregados = []
        self._emitir = emitir

    def enviar(self, destinatario_id: str, mensaje: str) -> None:
        if self.caido:
            raise ConnectionError(f"Proveedor de {self.canal} ({self.sede}) fuera de servicio.")
        if destinatario_id in self.destinatarios_con_fallo:
            raise RuntimeError(f"Destino invalido o rechazado por operador en {self.canal}: {destinatario_id}")
        registro = f"[{self.sede} / {self.canal}] -> {destinatario_id}: {mensaje}"
        self.entregados.append((destinatario_id, mensaje, registro))
        self._emitir(registro)


class NotificadorCorreoNorte(NotificadorSedeBase):
    def __init__(self, emitir=print):
        super().__init__("Norte", "correo institucional", emitir=emitir)


class NotificadorSMSSur(NotificadorSedeBase):
    def __init__(self, emitir=print):
        super().__init__("Sur", "SMS", emitir=emitir)


class FabricaSede(ABC):
    @abstractmethod
    def crear_regla_sede(self) -> ReglaSede:
        pass

    @abstractmethod
    def crear_notificador(self, emitir=print) -> NotificadorSedeBase:
        pass


class FabricaCampusNorte(FabricaSede):
    def crear_regla_sede(self) -> ReglaSede:
        return ReglaSede("Norte", time(6, 0), time(22, 0), "correo institucional")

    def crear_notificador(self, emitir=print) -> NotificadorSedeBase:
        return NotificadorCorreoNorte(emitir=emitir)


class FabricaCampusSur(FabricaSede):
    def crear_regla_sede(self) -> ReglaSede:
        return ReglaSede("Sur", time(7, 0), time(23, 0), "SMS")

    def crear_notificador(self, emitir=print) -> NotificadorSedeBase:
        return NotificadorSMSSur(emitir=emitir)


def construir_familia_sede(fabrica: FabricaSede, emitir=print) -> tuple:
    regla = fabrica.crear_regla_sede()
    notificador = fabrica.crear_notificador(emitir=emitir)
    if regla.codigo != notificador.sede or regla.canal != notificador.canal:
        raise ValueError("Familia de sede incoherente entre validador y notificador.")
    return regla, notificador


class PasarelaPagosSimulada(PasarelaPagos):
    def __init__(self, emitir=print):
        self.cargos = []
        self.reembolsos = []
        self._secuencia = 0
        self._emitir = emitir

    def cobrar(self, titular_id: str, monto: Dinero, referencia: str) -> str:
        self._secuencia += 1
        recibo = f"TX-CARGO-{self._secuencia}"
        self.cargos.append((recibo, titular_id, monto, referencia))
        self._emitir(f"[PasarelaPagos] Cargo aplicado {recibo}: {titular_id} por {monto.texto()} (ref {referencia})")
        return recibo

    def reembolsar(self, titular_id: str, monto: Dinero, referencia: str) -> str:
        self._secuencia += 1
        recibo = f"TX-REEMBOLSO-{self._secuencia}"
        self.reembolsos.append((recibo, titular_id, monto, referencia))
        self._emitir(f"[PasarelaPagos] Reembolso aplicado {recibo}: {titular_id} por {monto.texto()} (ref {referencia})")
        return recibo

    def cargos_de(self, titular_id: str) -> list:
        return [c for c in self.cargos if c[1] == titular_id]

    def reembolsos_de(self, titular_id: str) -> list:
        return [r for r in self.reembolsos if r[1] == titular_id]
