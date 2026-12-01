from datetime import time


class ValidadorHorario:
 
    def horario_valido(self, reserva):
        raise NotImplementedError("Este método debe ser implementado por las subclases.")

class ValidadorHorarioNorte(ValidadorHorario):
 
    APERTURA = time(6, 0)
    CIERRE = time(22, 0)
 
    def horario_valido(self, reserva):
        return self.APERTURA <= reserva.hora_inicio < reserva.hora_fin <= self.CIERRE
 
 
class ValidadorHorarioSur(ValidadorHorario):
 
    APERTURA = time(7, 0)
    CIERRE = time(23, 0)
 
    def horario_valido(self, reserva):
        return self.APERTURA <= reserva.hora_inicio < reserva.hora_fin <= self.CIERRE
