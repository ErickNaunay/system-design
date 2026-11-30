import copy
import re
import threading
from datetime import time

from adaptadores.api_rest import ApiReservas, ErrorApi
from dominio.franja_horaria import FranjaHoraria

PREFIJO = "/v2"
DURACIONES_SALA = (30, 60, 90)
CABECERA_CLAVE = "idempotency-key"
METODOS_IDEMPOTENTES = ("POST", "DELETE")
_FORMATO_HORA = re.compile(r"^(\d{2}):(\d{2})$")


class AlmacenIdempotencia:

    def __init__(self):
        self.por_clave = {}
        self.candado = threading.Lock()


class ApiReservasV2(ApiReservas):

    ACEPTA_IDEMPOTENCIA = True

    def __init__(self, fachada, reloj, usuarios, canchas, salas, recursos, repositorio=None, almacen_claves=None,
                 espacios=None, lista_espera=None, repositorio_garantias=None):
        super().__init__(fachada, reloj, usuarios, canchas, salas, recursos, repositorio)
        almacen = almacen_claves if almacen_claves is not None else AlmacenIdempotencia()
        self._por_clave = almacen.por_clave
        self._candado_claves = almacen.candado
        self._espacios = espacios or {}
        self._lista_espera = lista_espera
        self._garantias = repositorio_garantias
        self._rutas.append(("GET", ("espacios", "{}", "libres"), self._buscar_libres))
        self._rutas.append(("GET", ("finanzas", "reservas"), self._finanzas_reservas))
        self._rutas.append(("GET", ("finanzas", "reservas", "{}"), self._finanzas_reserva))
        self._rutas.append(("GET", ("cache", "estadisticas"), self._estadisticas_cache))
        self._rutas.append(("GET", ("pagos",), self._estado_pagos))
        self._rutas.append(("POST", ("pagos", "procesar"), self._procesar_pagos))
        self._rutas.append(("POST", ("pagos", "garantias"), self._pagar_garantia))
        self._rutas.append(("GET", ("pagos", "garantias", "{}"), self._ver_garantia))
        self._rutas.append(("GET", ("avisos",), self._estado_avisos))
        self._rutas.append(("POST", ("avisos", "procesar"), self._procesar_avisos))
        self._rutas.append(("POST", ("canchas", "{}", "espera"), self._anotar_espera))
        self._rutas.append(("GET", ("canchas", "{}", "espera"), self._ver_espera))
        self._rutas.append(("POST", ("canchas", "{}", "espera", "aceptar"), self._aceptar_espera))

    def _exigir_pagos(self):
        if self._fachada.cola_cobros is None or self._garantias is None:
            raise ErrorApi(404, "Los pagos no están activos.")

    def _garantia(self, id_reserva):
        if self._fachada.reserva_para_finanzas(id_reserva) is None:
            raise ErrorApi(404, f"No existe reserva con id {id_reserva}.")
        return self._garantias.obtener(id_reserva)

    @staticmethod
    def _solicitud_json(solicitud):
        datos = {"id": solicitud.id, "tipo": solicitud.tipo, "reserva": solicitud.id_reserva,
                 "usuario": solicitud.usuario.nombre}
        if solicitud.monto is not None:
            datos["monto"] = solicitud.monto.cantidad
        if solicitud.resultado is not None:
            datos["resultado"] = solicitud.resultado
        datos.update({"intentos": solicitud.intentos, "ultimo_error": solicitud.ultimo_error})
        return datos

    def _estado_pagos(self, consulta, cuerpo):
        self._exigir_pagos()
        cobros = getattr(self._fachada.pasarela, "cobros", None)
        reembolsadas = getattr(self._fachada.pasarela, "reembolsadas", None)
        cargos = [] if cobros is None else [
            {"transaccion": tx, "usuario": usuario.nombre, "monto": monto.cantidad,
             "reembolsada": reembolsadas is not None and tx in reembolsadas()}
            for tx, (usuario, monto) in cobros().items()]
        revision = self._fachada.revision_cobros
        return 200, {"cargos_en_tarjeta": cargos,
                     "pendientes": [self._solicitud_json(s) for s in self._fachada.cola_cobros.pendientes()],
                     "en_revision": [] if revision is None else [self._solicitud_json(s) for s in revision.pendientes()]}

    def _procesar_pagos(self, consulta, cuerpo):
        self._exigir_pagos()
        resumen = self._fachada.procesar_pagos()
        self._fachada.procesar_avisos()
        return 200, {"resumen": resumen, "pendientes": len(self._fachada.cola_cobros)}

    def _pagar_garantia(self, consulta, cuerpo):
        self._exigir_pagos()
        id_reserva = cuerpo.get("reserva")
        monto = cuerpo.get("monto")
        if type(id_reserva) is not int:
            raise ErrorApi(400, "El campo 'reserva' debe ser un id entero.")
        if type(monto) not in (int, float) or type(monto) is bool:
            raise ErrorApi(400, "El campo 'monto' debe ser un número.")
        garantia = self._garantia(id_reserva)
        if garantia is None:
            raise ErrorApi(409, f"La reserva {id_reserva} no requiere garantía.")
        if monto != garantia.monto().cantidad:
            raise ErrorApi(400, f"El monto de la garantía es {garantia.monto().cantidad}, no {monto}.")
        self._fachada.procesar_pagos()
        self._fachada.procesar_avisos()
        return 200, {"reserva": id_reserva, "monto": garantia.monto().cantidad,
                     "garantia": garantia.estado(), "transaccion": garantia.id_transaccion()}

    def _ver_garantia(self, id_reserva, consulta, cuerpo):
        self._exigir_pagos()
        garantia = self._garantia(id_reserva)
        if garantia is None:
            raise ErrorApi(404, f"La reserva {id_reserva} no tiene garantía.")
        return 200, {"reserva": garantia.id_reserva(),
                     "estado": garantia.estado(), "monto": garantia.monto().cantidad,
                     "transaccion": garantia.id_transaccion(), "reembolsado": garantia.reembolsado().cantidad}

    @staticmethod
    def _aviso_json(aviso):
        return {"id": aviso.id, "para": aviso.destinatario.nombre, "mensaje": aviso.mensaje,
                "intentos": aviso.intentos, "ultimo_error": aviso.ultimo_error}

    def _estado_avisos(self, consulta, cuerpo):
        return 200, {"pendientes": [self._aviso_json(a) for a in self._fachada.cola_avisos.pendientes()],
                     "muertos": [self._aviso_json(a) for a in self._fachada.revision_avisos.pendientes()]}

    def _procesar_avisos(self, consulta, cuerpo):
        resumen = self._fachada.procesar_avisos()
        return 200, {"resumen": resumen, "pendientes": len(self._fachada.cola_avisos),
                     "muertos": len(self._fachada.revision_avisos)}

    def _estadisticas_cache(self, consulta, cuerpo):
        if self._fachada.cache is None:
            raise ErrorApi(404, "La caché de disponibilidad no está activa.")
        return 200, self._fachada.cache.estadisticas()

    def _lista(self):
        if self._lista_espera is None:
            raise ErrorApi(404, "La lista de espera no está disponible.")
        return self._lista_espera

    def _anotar_espera(self, id_cancha, consulta, cuerpo):
        cancha = self._buscar(self._canchas, id_cancha, "cancha")
        usuario, fecha, hora = self._datos_reserva(cuerpo)
        lista = self._lista()
        try:
            lista.anotar(usuario, cancha, fecha, time(hora, 0))
        except ValueError as error:
            raise ErrorApi(409, str(error))
        posicion = len(lista.fila(cancha, fecha, time(hora, 0)))
        return 201, {"cancha": cancha.lugar, "usuario": usuario.ID, "fecha": fecha.isoformat(),
                     "hora": hora, "posicion": posicion}

    def _ver_espera(self, id_cancha, consulta, cuerpo):
        cancha = self._buscar(self._canchas, id_cancha, "cancha")
        fecha = self._fecha(consulta.get("fecha"))
        texto_hora = consulta.get("hora")
        if texto_hora is None or not texto_hora.isdigit():
            raise ErrorApi(400, "El parámetro 'hora' debe ser un número entero.")
        hora = self._hora(int(texto_hora))
        lista = self._lista()
        lista.revisar_vencimientos()
        self._fachada.procesar_avisos()
        oferta = lista.oferta(cancha, fecha, time(hora, 0))
        return 200, {"cancha": cancha.lugar, "fecha": fecha.isoformat(), "hora": hora,
                     "fila": [usuario.ID for usuario in lista.fila(cancha, fecha, time(hora, 0))],
                     "oferta": None if oferta is None else {"usuario": oferta.usuario.ID,
                                                            "vence": oferta.vence.strftime("%H:%M")}}

    def _aceptar_espera(self, id_cancha, consulta, cuerpo):
        cancha = self._buscar(self._canchas, id_cancha, "cancha")
        usuario, fecha, hora = self._datos_reserva(cuerpo)
        lista = self._lista()
        try:
            reserva = lista.aceptar(usuario, cancha, fecha, time(hora, 0))
        except ValueError as error:
            self._fachada.procesar_avisos()
            raise ErrorApi(409, str(error))
        self._fachada.procesar_avisos()
        return 201, {"id": reserva.id, "cancha": cancha.lugar, "usuario": usuario.ID,
                     "fecha": fecha.isoformat(), "hora": hora, "estado": reserva.estado}

    def _finanzas_reservas(self, consulta, cuerpo):
        return 200, {"reservas": [{"id": id_reserva, "estado": estado}
                                  for id_reserva, estado in self._fachada.reservas_para_finanzas()]}

    def _finanzas_reserva(self, id_reserva, consulta, cuerpo):
        resultado = self._fachada.reserva_para_finanzas(id_reserva)
        if resultado is None:
            raise ErrorApi(404, f"No existe reserva con id {id_reserva}.")
        return 200, {"id": resultado[0], "estado": resultado[1]}

    def _buscar_libres(self, id_espacio, consulta, cuerpo):
        nodo = self._buscar(self._espacios, id_espacio, "espacio")
        fecha = self._fecha(consulta.get("fecha"))
        desde = self._hora_texto(consulta.get("desde"), "desde")
        hasta = self._hora_texto(consulta.get("hasta"), "hasta")
        if desde >= hasta:
            raise ErrorApi(400, "'desde' debe ser anterior a 'hasta'.")
        libres = nodo.buscar_libres(fecha, FranjaHoraria(desde, hasta))
        return 200, {"espacio": nodo.nombre(), "fecha": fecha.isoformat(),
                     "desde": desde.strftime("%H:%M"), "hasta": hasta.strftime("%H:%M"),
                     "libres": [{"ruta": ruta, "tipo": libre.tipo(), "nombre": libre.nombre()}
                                for ruta, libre in libres]}

    @staticmethod
    def _hora_texto(texto, campo):
        coincide = _FORMATO_HORA.match(texto) if type(texto) is str else None
        if coincide is None:
            raise ErrorApi(400, f"El parámetro '{campo}' debe ser HH:MM, por ejemplo 14:00.")
        horas, minutos = (int(parte) for parte in coincide.groups())
        if horas > 23 or minutos > 59:
            raise ErrorApi(400, f"El parámetro '{campo}' no es una hora válida.")
        return time(horas, minutos)

    def manejar(self, metodo, ruta, cuerpo=None, cabeceras=None):
        self._exigir_en_linea()
        if not (ruta == PREFIJO or ruta.startswith(PREFIJO + "/") or ruta.startswith(PREFIJO + "?")):
            return 404, {"error": f"Ruta no encontrada en {PREFIJO}: {metodo} {ruta}"}

        ruta_interna = ruta[len(PREFIJO):] or "/"
        cuerpo = cuerpo or {}
        cabeceras = {k.lower(): v for k, v in (cabeceras or {}).items()}
        clave = cabeceras.get(CABECERA_CLAVE)

        if clave is None or metodo.upper() not in METODOS_IDEMPOTENTES:
            return super().manejar(metodo, ruta_interna, cuerpo)

        with self._candado_claves:
            guardada = self._por_clave.get(clave)
            if guardada is not None:
                metodo_g, ruta_g, cuerpo_g, respuesta_g = guardada
                motivo = self._diferencia(metodo_g, ruta_g, cuerpo_g, metodo.upper(), ruta, cuerpo)
                if motivo:
                    return 422, {"error": f"La clave de idempotencia '{clave}' ya se usó con otra petición: {motivo}."}
                return copy.deepcopy(respuesta_g)

            respuesta = super().manejar(metodo, ruta_interna, cuerpo)
            self._por_clave[clave] = (metodo.upper(), ruta, copy.deepcopy(cuerpo), copy.deepcopy(respuesta))
            return respuesta

    @staticmethod
    def _diferencia(metodo_g, ruta_g, cuerpo_g, metodo, ruta, cuerpo):
        if metodo_g != metodo:
            return f"el método cambió ({metodo_g} -> {metodo})"
        if ruta_g != ruta:
            return f"la ruta cambió ({ruta_g} -> {ruta})"
        if cuerpo_g != cuerpo:
            campos = sorted(k for k in set(cuerpo_g) | set(cuerpo) if cuerpo_g.get(k) != cuerpo.get(k))
            return f"el cuerpo cambió en: {', '.join(campos)}"
        return ""

    def _disponibilidad_sala(self, id_sala, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        fecha = self._fecha(consulta.get("fecha"))
        texto_duracion = consulta.get("duracion_min")
        if texto_duracion is None or not texto_duracion.isdigit():
            raise ErrorApi(400, "El parámetro 'duracion_min' debe ser un número entero (30, 60 o 90).")
        self._rechazar_hora(consulta)
        franja = self._franja_sala(consulta.get("inicio"), int(texto_duracion))
        disponible = self._fachada.consultar_disponibilidad(sala, fecha, franja)
        return 200, {"espacio": sala.nombre(), "fecha": fecha.isoformat(), **self._franja_json(franja),
                     "disponible": disponible}

    def _listar_reservas_sala(self, id_sala, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        return 200, {"sala": sala.nombre(), "reservas": [
            {"id": r.id, "usuario": r.titular_id, "fecha": r.fecha.isoformat(),
             **self._franja_json(r.franja), "estado": r.estado}
            for r in sala.reservas()]}

    def _reservar_sala(self, id_sala, consulta, cuerpo):
        sala = self._buscar(self._salas, id_sala, "sala")
        usuario = self._usuario(cuerpo)
        fecha = self._fecha(cuerpo.get("fecha"))
        self._rechazar_hora(cuerpo)
        franja = self._franja_sala(cuerpo.get("inicio"), cuerpo.get("duracion_min"))
        try:
            reserva = sala.reservar(usuario, fecha, franja)
        except ValueError as error:
            raise ErrorApi(409, str(error))
        return 201, {"id": reserva.id, "sala": sala.nombre(), "usuario": usuario.ID,
                     "fecha": fecha.isoformat(), **self._franja_json(franja), "estado": reserva.estado}

    @staticmethod
    def _rechazar_hora(datos):
        if "hora" in datos:
            raise ErrorApi(400, "En /v2 las salas usan 'inicio' (\"18:30\") y 'duracion_min', no 'hora'.")

    @staticmethod
    def _franja_sala(texto_inicio, duracion_min):
        if type(texto_inicio) is not str or not _FORMATO_HORA.match(texto_inicio):
            raise ErrorApi(400, "El campo 'inicio' debe ser un texto HH:MM, por ejemplo \"18:30\".")
        horas, minutos = (int(parte) for parte in _FORMATO_HORA.match(texto_inicio).groups())
        if horas > 23 or minutos not in (0, 30):
            raise ErrorApi(400, "El 'inicio' debe ser en punto o a la media hora (HH:00 o HH:30).")
        if type(duracion_min) is not int or duracion_min not in DURACIONES_SALA:
            raise ErrorApi(400, f"El campo 'duracion_min' debe ser uno de {DURACIONES_SALA}.")
        inicio = horas * 60 + minutos
        fin = inicio + duracion_min
        if fin >= 24 * 60:
            raise ErrorApi(400, "La reserva de sala debe terminar antes de medianoche.")
        return FranjaHoraria(time(horas, minutos), time(fin // 60, fin % 60))

    @staticmethod
    def _franja_json(franja):
        inicio = franja.hora_inicio.hour * 60 + franja.hora_inicio.minute
        fin = franja.hora_fin.hour * 60 + franja.hora_fin.minute
        return {"inicio": franja.hora_inicio.strftime("%H:%M"), "duracion_min": fin - inicio,
                "fin": franja.hora_fin.strftime("%H:%M")}
