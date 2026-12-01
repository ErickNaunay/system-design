from datetime import date, time

from dominio.franja_horaria import FranjaHoraria

HORA_MINIMA = 0
HORA_MAXIMA = 22


class ErrorApi(Exception):

    def __init__(self, codigo, mensaje):
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje


class ApiReservas:

    ACEPTA_IDEMPOTENCIA = False

    def __init__(self, fachada, reloj, usuarios, canchas, salas, recursos, repositorio=None):
        self._fachada = fachada
        self._reloj = reloj
        self._usuarios = usuarios
        self._canchas = canchas
        self._salas = salas
        self._recursos = recursos
        self.caida = False
        self._repositorio = repositorio if repositorio is not None else fachada.repositorio

        self._rutas = [
            ("GET", ("canchas", "{}", "disponibilidad"), self._disponibilidad_cancha),
            ("GET", ("salas", "{}", "disponibilidad"), self._disponibilidad_sala),
            ("GET", ("recursos", "{}", "disponibilidad"), self._disponibilidad_recurso),
            ("POST", ("canchas", "{}", "reservas"), self._reservar_cancha),
            ("POST", ("salas", "{}", "reservas"), self._reservar_sala),
            ("POST", ("recursos", "{}", "reservas"), self._reservar_recurso),
            ("DELETE", ("reservas", "{}"), self._cancelar_reserva_cancha),
            ("DELETE", ("recursos", "{}", "reservas", "{}"), self._cancelar_reserva_recurso),
            ("DELETE", ("salas", "{}", "reservas", "{}"), self._cancelar_reserva_sala),
            ("GET", ("salud",), self._salud),
            ("GET", ("salas", "{}", "reservas"), self._listar_reservas_sala),
        ]

    def manejar(self, metodo, ruta, cuerpo=None, cabeceras=None):
        self._exigir_en_linea()
        try:
            camino, consulta = self._separar_ruta(ruta)
            for metodo_ruta, patron, manejador in self._rutas:
                ids = self._coincide(patron, camino)
                if metodo_ruta == metodo.upper() and ids is not None:
                    return manejador(*ids, consulta=consulta, cuerpo=cuerpo or {})
            raise ErrorApi(404, f"Ruta no encontrada: {metodo} {ruta}")
        except ErrorApi as error:
            return error.codigo, {"error": error.mensaje}

    def _listar_reservas_sala(self, id_sala, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        return 200, {"sala": sala.nombre(), "reservas": [
            {"id": r.id, "usuario": r.titular_id, "fecha": r.fecha.isoformat(), "hora": r.hora_inicio.hour,
             "desde": r.franja.hora_inicio.strftime("%H:%M"), "hasta": r.franja.hora_fin.strftime("%H:%M"),
             "estado": r.estado}
            for r in sala.reservas()]}

    def _exigir_en_linea(self):
        if self.caida:
            raise ConnectionError("La instancia no responde.")

    def _salud(self, consulta, cuerpo):
        return 200, {"estado": "ok"}

    def _disponibilidad_cancha(self, id_cancha, consulta, cuerpo):
        return self._disponibilidad(self._buscar(self._canchas, id_cancha, "cancha"), consulta)

    def _disponibilidad_sala(self, id_sala, consulta, cuerpo):
        return self._disponibilidad(self._buscar(self._salas, id_sala, "sala"), consulta)

    def _disponibilidad_recurso(self, id_recurso, consulta, cuerpo):
        return self._disponibilidad(self._buscar(self._recursos, id_recurso, "recurso"), consulta)

    def _disponibilidad(self, nodo, consulta):
        fecha = self._fecha(consulta.get("fecha"))

        texto_hora = consulta.get("hora")
        if texto_hora is None or not texto_hora.isdigit():
            raise ErrorApi(400, "El parámetro 'hora' debe ser un número entero.")
        hora = self._hora(int(texto_hora))
        disponible = self._fachada.consultar_disponibilidad(nodo, fecha, self._franja(hora))
        return 200, {"espacio": nodo.nombre(), "fecha": fecha.isoformat(), "hora": hora, "disponible": disponible}


    def _reservar_cancha(self, id_cancha, consulta, cuerpo):
        cancha = self._buscar(self._canchas, id_cancha, "cancha")
        usuario, fecha, hora = self._datos_reserva(cuerpo)

        try:
            reserva = self._fachada.reservar_cancha(usuario, cancha, time(hora, 0), fecha, self._reloj.ahora())
        except ValueError as error:

            raise ErrorApi(403, str(error))
        if reserva is None:
            raise ErrorApi(409, f"No se pudo reservar la cancha {cancha.lugar} el {fecha} a las {hora}.")
        self._repositorio.guardar(reserva)
        id_reserva = reserva.id
        return 201, {"id": id_reserva, "cancha": cancha.lugar, "usuario": usuario.ID,
                     "fecha": fecha.isoformat(), "hora": hora, "estado": reserva.estado}

    def _reservar_sala(self, id_sala, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        usuario, fecha, hora = self._datos_reserva(cuerpo)
        try:
            reserva = sala.reservar(usuario, fecha, self._franja(hora))
        except ValueError as error:
            raise ErrorApi(409, str(error))
        return 201, {"id": reserva.id, "sala": sala.nombre(), "usuario": usuario.ID,
                     "fecha": fecha.isoformat(), "hora": hora, "estado": reserva.estado}

    def _reservar_recurso(self, id_recurso, consulta, cuerpo):
        equipo = self._buscar(self._recursos, id_recurso, "recurso")
        usuario, fecha, hora = self._datos_reserva(cuerpo)
        try:
            reserva = equipo.reservar(usuario, fecha, self._franja(hora))
        except ValueError as error:
            raise ErrorApi(409, str(error))
        return 201, {"id": reserva.id, "recurso": equipo.nombre(), "usuario": usuario.ID,
                     "fecha": fecha.isoformat(), "hora": hora, "estado": reserva.estado}


    def _cancelar_reserva_cancha(self, id_reserva, consulta, cuerpo):
        reserva = self._repositorio.obtener(id_reserva)
        if reserva is None:
            raise ErrorApi(404, f"No existe reserva con id {id_reserva}.")
        usuario = self._usuario(cuerpo)
        estado = self._fachada.cancelar_reserva(usuario, reserva, self._reloj.ahora())
        if estado is None:
            raise ErrorApi(409, f"La reserva {id_reserva} no se pudo cancelar.")
        return 200, {"id": id_reserva, "estado": estado}


    def _cancelar_reserva_sala(self, id_sala, id_reserva, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        usuario = self._usuario(cuerpo)
        if sala.reserva(id_reserva) is None:
            raise ErrorApi(404, f"No existe la reserva {id_reserva} de la sala {id_sala}.")
        estado = self._fachada.cancelar_reserva_sala(usuario, sala, id_reserva, self._reloj.ahora())
        if estado is None:
            raise ErrorApi(409, f"La reserva {id_reserva} de la sala {id_sala} no se pudo cancelar.")
        return 200, {"id": id_reserva, "estado": estado}

    def _cancelar_reserva_recurso(self, id_recurso, id_reserva, consulta, cuerpo):
        equipo = self._buscar(self._recursos, id_recurso, "recurso")
        usuario = self._usuario(cuerpo)
        recurso = equipo.recurso()
        reserva = next((r for r in recurso.reservas() if r.id == id_reserva), None)
        if reserva is None:
            raise ErrorApi(404, f"No existe la reserva {id_reserva} del recurso {id_recurso}.")
        if reserva.titular_id != usuario.ID:
            raise ErrorApi(403, f"{usuario.nombre} no puede cancelar una reserva que no es suya.")
        try:
            cancelada = recurso.cancelar(id_reserva)
        except ValueError as error:
            raise ErrorApi(409, str(error))
        return 200, {"id": cancelada.id, "estado": cancelada.estado}


    def _datos_reserva(self, cuerpo):
        usuario = self._usuario(cuerpo)
        fecha = self._fecha(cuerpo.get("fecha"))
        hora = self._hora(cuerpo.get("hora"))
        return usuario, fecha, hora

    def _usuario(self, cuerpo):
        id_usuario = cuerpo.get("usuario")
        if type(id_usuario) is not int:
            raise ErrorApi(400, "El campo 'usuario' debe ser un id entero.")
        return self._buscar(self._usuarios, id_usuario, "usuario")

    @staticmethod
    def _hora(hora):

        if type(hora) is not int:
            raise ErrorApi(400, "El campo 'hora' debe ser un número entero, por ejemplo 18.")
        if not (HORA_MINIMA <= hora <= HORA_MAXIMA):
            raise ErrorApi(400, f"La hora debe estar entre {HORA_MINIMA} y {HORA_MAXIMA}.")
        return hora

    @staticmethod
    def _fecha(texto):
        if type(texto) is not str:
            raise ErrorApi(400, "El campo 'fecha' debe ser un texto con formato AAAA-MM-DD.")
        try:
            return date.fromisoformat(texto)
        except ValueError:
            raise ErrorApi(400, f"Fecha inválida: {texto}. Use AAAA-MM-DD.")

    @staticmethod
    def _franja(hora):
        return FranjaHoraria(time(hora, 0), time(hora + 1, 0))

    @staticmethod
    def _buscar(registro, id_, nombre):
        if id_ not in registro:
            raise ErrorApi(404, f"No existe {nombre} con id {id_}.")
        return registro[id_]

    @staticmethod
    def _separar_ruta(ruta):
        camino, _, texto_consulta = ruta.partition("?")
        partes = [p for p in camino.split("/") if p]
        consulta = {}
        for par in texto_consulta.split("&"):
            if par:
                clave, _, valor = par.partition("=")
                consulta[clave] = valor
        return partes, consulta

    @staticmethod
    def _coincide(patron, partes):
        if len(patron) != len(partes):
            return None
        ids = []
        for esperado, real in zip(patron, partes):
            if esperado == "{}":
                if not real.isdigit():
                    return None
                ids.append(int(real))
            elif esperado != real:
                return None
        return ids
