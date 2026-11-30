from datetime import datetime, timedelta

from dominio.valores import ValoresImportantes


# Strategy: prioridad
class EstrategiaPrioridad:
 
    def prioridad(self, hora_inicio):
        raise NotImplementedError
 
 
class ConPrioridad(EstrategiaPrioridad):
 
    def prioridad(self, hora_inicio):
        return hora_inicio <= ValoresImportantes.get_valores().limite_prioridad
 
 
class SinPrioridad(EstrategiaPrioridad):
 
    def prioridad(self, hora_inicio):
        return False
 
 
# Strategy
class EstrategiaNoshow:
 
    def noshow(self, reserva, momento_cancelacion):
        raise NotImplementedError
 
 
class NoShowRegular(EstrategiaNoshow):
 
    def noshow(self, reserva, momento_cancelacion):
        inicio = datetime.combine(reserva.fecha, reserva.hora_inicio)
        ventana = timedelta(minutes=ValoresImportantes.get_valores().noshow_estudiantes)
        return inicio - momento_cancelacion < ventana
 
 
class NoShowCapitan(EstrategiaNoshow):
 
    def noshow(self, reserva, momento_cancelacion):
        inicio = datetime.combine(reserva.fecha, reserva.hora_inicio)
        ventana = timedelta(minutes=ValoresImportantes.get_valores().noshow_capitanes)
        return inicio - momento_cancelacion < ventana
 
 
class AnulacionAdministrador(EstrategiaNoshow):
 
    def noshow(self, reserva, momento_cancelacion):
        return False
