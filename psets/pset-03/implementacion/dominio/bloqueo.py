import copy


# Prototype: bloqueo
class Bloqueo:
 
    def __init__(self, motivo, hora_inicio, hora_fin, equipo):
        self.motivo = motivo
        self.hora_inicio = hora_inicio
        self.hora_fin = hora_fin
        self.equipo = list(equipo)
        self.cancha = None
        self.fecha = None
 
    def clonar(self, cancha, fecha):
        clon = copy.deepcopy(self)
        clon.cancha = cancha
        clon.fecha = fecha
        return clon
