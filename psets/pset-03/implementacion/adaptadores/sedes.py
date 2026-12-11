from casos_de_uso.puertos import INotificador, SedeFactory, ValidadorHorario
from dominio.value_objects import FranjaHoraria


class ValidadorHorarioNorte(ValidadorHorario):
    def es_valido(self, franja: FranjaHoraria) -> bool:
        return 6 <= franja.inicio_dt.hour and (
            franja.fin_dt.hour < 22 or (franja.fin_dt.hour == 22 and franja.fin_dt.minute == 0)
        )


class ValidadorHorarioSur(ValidadorHorario):
    def es_valido(self, franja: FranjaHoraria) -> bool:
        return 7 <= franja.inicio_dt.hour and (
            franja.fin_dt.hour < 23 or (franja.fin_dt.hour == 23 and franja.fin_dt.minute == 0)
        )


class EmailNorteNotificador(INotificador):
    def __init__(self):
        self.caido = False
        self.enviados = []

    def enviar(self, destinatario: str, mensaje: str) -> None:
        if self.caido:
            raise ConnectionError("Proveedor Email Campus Norte fuera de servicio.")
        registro = f"[Email Norte -> {destinatario}] {mensaje}"
        self.enviados.append(registro)
        print(f"    {registro}")


class SMSSurNotificador(INotificador):
    def __init__(self):
        self.caido = False
        self.enviados = []

    def enviar(self, destinatario: str, mensaje: str) -> None:
        if self.caido:
            raise ConnectionError("Proveedor SMS Campus Sur fuera de servicio.")
        registro = f"[SMS Sur -> {destinatario}] {mensaje}"
        self.enviados.append(registro)
        print(f"    {registro}")


class SedeNorteFactory(SedeFactory):
    def __init__(self, notificador: EmailNorteNotificador):
        self._notificador = notificador

    def crear_validador(self) -> ValidadorHorario:
        return ValidadorHorarioNorte()

    def crear_notificador(self) -> INotificador:
        return self._notificador


class SedeSurFactory(SedeFactory):
    def __init__(self, notificador: SMSSurNotificador):
        self._notificador = notificador

    def crear_validador(self) -> ValidadorHorario:
        return ValidadorHorarioSur()

    def crear_notificador(self) -> INotificador:
        return self._notificador