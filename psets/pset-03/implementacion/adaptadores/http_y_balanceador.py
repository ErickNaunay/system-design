import json
from threading import RLock

from casos_de_uso.servicios import (
    ErrorAutorizacion,
    ErrorConflictoNegocio,
    ErrorNoEncontrado,
    ErrorPagoRequerido,
)
from dominio.valores import FranjaHoraria


class SolicitudHTTP:
    def __init__(self, metodo: str, ruta: str, query=None, cuerpo=None, cabeceras=None):
        self.metodo = metodo.upper()
        self.ruta = ruta
        self.query = dict(query) if query is not None else {}
        self.cuerpo = dict(cuerpo) if cuerpo is not None else None
        self.cabeceras = dict(cabeceras) if cabeceras is not None else {}


class RespuestaHTTP:
    def __init__(self, estado: int, cuerpo=None, cabeceras=None):
        self.estado = estado
        self.cuerpo = dict(cuerpo) if cuerpo is not None else {}
        self.cabeceras = dict(cabeceras) if cabeceras is not None else {}


class AlmacenIdempotenciaCompartido:
    def __init__(self):
        self._registros = {}
        self._lock = RLock()

    @staticmethod
    def _huella(cuerpo) -> str:
        return json.dumps(cuerpo or {}, sort_keys=True, separators=(",", ":"))

    def verificar(self, ambito: str, clave: str, cuerpo):
        huella_nueva = self._huella(cuerpo)
        with self._lock:
            guardado = self._registros.get((ambito, clave))
            if guardado is None:
                return None
            if guardado["huella"] != huella_nueva:
                return RespuestaHTTP(
                    422,
                    {"error": f"Idempotency-Key '{clave}' ya fue utilizada con parametros distintos."},
                )
            return RespuestaHTTP(guardado["estado"], dict(guardado["cuerpo"]))

    def registrar(self, ambito: str, clave: str, cuerpo, respuesta: RespuestaHTTP) -> None:
        with self._lock:
            self._registros[(ambito, clave)] = {
                "huella": self._huella(cuerpo),
                "estado": respuesta.estado,
                "cuerpo": dict(respuesta.cuerpo),
            }

    def total_claves(self) -> int:
        with self._lock:
            return len(self._registros)


class InstanciaAPI:
    def __init__(
        self,
        nombre: str,
        almacen_idempotencia: AlmacenIdempotenciaCompartido,
        cu_buscar,
        cu_reservar,
        cu_cancelar,
        cu_consultar_reserva,
        cu_pagos,
        cu_unirse_espera,
        cu_aceptar_oferta,
        revisar_vencimientos_fn,
    ):
        self.nombre = nombre
        self.sana = True
        self._idempotencia = almacen_idempotencia
        self._cu_buscar = cu_buscar
        self._cu_reservar = cu_reservar
        self._cu_cancelar = cu_cancelar
        self._cu_consultar = cu_consultar_reserva
        self._cu_pagos = cu_pagos
        self._cu_unirse_espera = cu_unirse_espera
        self._cu_aceptar_oferta = cu_aceptar_oferta
        self._revisar_vencimientos = revisar_vencimientos_fn

    def caer(self) -> None:
        self.sana = False

    def recuperar(self) -> None:
        self.sana = True

    def health_check(self) -> bool:
        return self.sana

    def manejar(self, solicitud: SolicitudHTTP) -> RespuestaHTTP:
        if not self.sana:
            return RespuestaHTTP(503, {"error": f"Instancia {self.nombre} fuera de servicio."})

        if solicitud.metodo == "GET" and solicitud.ruta == "/health":
            return RespuestaHTTP(200, {"instancia": self.nombre, "estado": "OK"})

        try:
            if solicitud.ruta.startswith("/v1/"):
                resp = self._manejar_v1(solicitud)
            elif solicitud.ruta.startswith("/v2/"):
                resp = self._manejar_v2(solicitud)
            else:
                resp = RespuestaHTTP(404, {"error": f"Ruta desconocida: {solicitud.ruta}"})
        except ErrorNoEncontrado as err:
            resp = RespuestaHTTP(404, {"error": str(err)})
        except ErrorAutorizacion as err:
            resp = RespuestaHTTP(403, {"error": str(err)})
        except ErrorPagoRequerido as err:
            resp = RespuestaHTTP(402, {"error": str(err)})
        except TimeoutError as err:
            resp = RespuestaHTTP(410, {"error": str(err)})
        except ErrorConflictoNegocio as err:
            resp = RespuestaHTTP(409, {"error": str(err)})
        except ValueError as err:
            resp = RespuestaHTTP(400, {"error": str(err)})

        resp.cabeceras["X-Instancia"] = self.nombre
        return resp

    def _manejar_v1(self, solicitud: SolicitudHTTP) -> RespuestaHTTP:
        ruta = solicitud.ruta
        if solicitud.metodo == "GET" and ruta == "/v1/disponibilidad":
            q = solicitud.query
            if "nodo" not in q or "fecha" not in q or "hora" not in q:
                return RespuestaHTTP(400, {"error": "Faltan parametros nodo, fecha u hora en /v1/disponibilidad."})
            franja = FranjaHoraria.desde_hora_entera(q["fecha"], int(q["hora"]), 60)
            res = self._cu_buscar.ejecutar(q["nodo"], franja, silencioso=bool(q.get("silencioso", False)))
            return RespuestaHTTP(
                200,
                {
                    "version": "v1",
                    "nodo": res["nodo"],
                    "fecha": q["fecha"],
                    "hora": int(q["hora"]),
                    "disponibles": res["disponibles"],
                    "origen": res["origen"],
                },
            )

        if solicitud.metodo == "POST" and ruta == "/v1/reservas":
            c = solicitud.cuerpo or {}
            for campo in ("solicitante", "recurso", "fecha", "hora"):
                if campo not in c:
                    return RespuestaHTTP(400, {"error": f"Falta campo obligatorio '{campo}' en /v1/reservas."})
            franja = FranjaHoraria.desde_hora_entera(c["fecha"], c["hora"], 60)
            creada = self._cu_reservar.ejecutar(
                solicitante_id=c["solicitante"],
                codigo_recurso=c["recurso"],
                franja=franja,
                id_garantia_previa=c.get("id_garantia", ""),
                cobrar_garantia_automatica=c.get("cobrar_automatico", True),
            )
            return RespuestaHTTP(
                201,
                {
                    "version": "v1",
                    "id": creada["id"],
                    "solicitante": creada["solicitante"],
                    "recurso": creada["recurso"],
                    "fecha": creada["fecha"],
                    "hora": creada["hora"],
                    "estado": creada["estado"],
                    "id_garantia": creada["id_garantia"],
                },
            )

        if solicitud.metodo == "GET" and ruta.startswith("/v1/reservas/"):
            id_res = ruta.split("/")[-1]
            datos = self._cu_consultar.ejecutar(id_res)
            return RespuestaHTTP(
                200,
                {
                    "version": "v1",
                    "id": datos["id"],
                    "solicitante": datos["solicitante"],
                    "recurso": datos["recurso"],
                    "fecha": datos["fecha"],
                    "hora": datos["hora"],
                    "horas_equivalentes": round(datos["duracion_min"] / 60, 2),
                    "estado": datos["estado"],
                },
            )

        if solicitud.metodo == "DELETE" and ruta.startswith("/v1/reservas/"):
            id_res = ruta.split("/")[-1]
            c = solicitud.cuerpo or {}
            if "actor" not in c:
                return RespuestaHTTP(400, {"error": "Falta 'actor' para cancelar."})
            res = self._cu_cancelar.ejecutar(id_res, c["actor"], c.get("motivo", ""))
            return RespuestaHTTP(200, {"version": "v1", **res})

        return RespuestaHTTP(404, {"error": f"Endpoint v1 desconocido: {solicitud.metodo} {ruta}"})

    def _manejar_v2(self, solicitud: SolicitudHTTP) -> RespuestaHTTP:
        ruta = solicitud.ruta

        if solicitud.metodo == "GET" and ruta == "/v2/disponibilidad":
            q = solicitud.query
            for campo in ("nodo", "fecha", "inicio", "duracion_min"):
                if campo not in q:
                    return RespuestaHTTP(400, {"error": f"Falta '{campo}' en /v2/disponibilidad."})
            franja = FranjaHoraria.desde_texto(q["fecha"], q["inicio"], int(q["duracion_min"]))
            res = self._cu_buscar.ejecutar(q["nodo"], franja, silencioso=bool(q.get("silencioso", False)))
            return RespuestaHTTP(
                200,
                {
                    "version": "v2",
                    "nodo": res["nodo"],
                    "fecha": q["fecha"],
                    "inicio": q["inicio"],
                    "duracion_min": int(q["duracion_min"]),
                    "disponibles": res["disponibles"],
                    "origen": res["origen"],
                },
            )

        if solicitud.metodo == "POST" and ruta == "/v2/pagos":
            clave = solicitud.cabeceras.get("Idempotency-Key", "").strip()
            if not clave:
                return RespuestaHTTP(400, {"error": "Cabecera Idempotency-Key obligatoria en POST /v2/pagos."})
            previa = self._idempotencia.verificar("POST:/v2/pagos", clave, solicitud.cuerpo)
            if previa is not None:
                return previa

            c = solicitud.cuerpo or {}
            for campo in ("titular", "id_reserva", "monto_centavos"):
                if campo not in c:
                    return RespuestaHTTP(400, {"error": f"Falta '{campo}' en POST /v2/pagos."})
            creado = self._cu_pagos.ejecutar(
                titular_id=c["titular"],
                id_reserva=c["id_reserva"],
                monto_centavos=c["monto_centavos"],
                moneda=c.get("moneda", "USD"),
            )
            respuesta = RespuestaHTTP(201, {"version": "v2", **creado})
            self._idempotencia.registrar("POST:/v2/pagos", clave, solicitud.cuerpo, respuesta)
            return respuesta

        if solicitud.metodo == "POST" and ruta == "/v2/reservas":
            clave = solicitud.cabeceras.get("Idempotency-Key", "").strip()
            if clave:
                previa = self._idempotencia.verificar("POST:/v2/reservas", clave, solicitud.cuerpo)
                if previa is not None:
                    return previa

            c = solicitud.cuerpo or {}
            for campo in ("solicitante", "recurso", "fecha", "inicio", "duracion_min"):
                if campo not in c:
                    return RespuestaHTTP(400, {"error": f"Falta '{campo}' en POST /v2/reservas."})
            franja = FranjaHoraria.desde_texto(c["fecha"], c["inicio"], c["duracion_min"])
            creada = self._cu_reservar.ejecutar(
                solicitante_id=c["solicitante"],
                codigo_recurso=c["recurso"],
                franja=franja,
                id_garantia_previa=c.get("id_garantia", ""),
                cobrar_garantia_automatica=c.get("cobrar_automatico", True),
                notas=c.get("notas", ""),
            )
            respuesta = RespuestaHTTP(
                201,
                {
                    "version": "v2",
                    "id": creada["id"],
                    "subreservas": creada["subreservas"],
                    "solicitante": creada["solicitante"],
                    "recurso": creada["recurso"],
                    "fecha": creada["fecha"],
                    "inicio": creada["inicio"],
                    "duracion_min": creada["duracion_min"],
                    "estado": creada["estado"],
                    "id_garantia": creada["id_garantia"],
                },
            )
            if clave:
                self._idempotencia.registrar("POST:/v2/reservas", clave, solicitud.cuerpo, respuesta)
            return respuesta

        if solicitud.metodo == "GET" and ruta.startswith("/v2/reservas/"):
            id_res = ruta.split("/")[-1]
            datos = self._cu_consultar.ejecutar(id_res)
            return RespuestaHTTP(
                200,
                {
                    "version": "v2",
                    "id": datos["id"],
                    "solicitante": datos["solicitante"],
                    "recurso": datos["recurso"],
                    "fecha": datos["fecha"],
                    "inicio": datos["inicio"],
                    "duracion_min": datos["duracion_min"],
                    "estado": datos["estado"],
                    "id_garantia": datos["id_garantia"],
                },
            )

        if solicitud.metodo == "DELETE" and ruta.startswith("/v2/reservas/"):
            id_res = ruta.split("/")[-1]
            c = solicitud.cuerpo or {}
            if "actor" not in c:
                return RespuestaHTTP(400, {"error": "Falta 'actor' para cancelar."})
            res = self._cu_cancelar.ejecutar(id_res, c["actor"], c.get("motivo", ""))
            return RespuestaHTTP(200, {"version": "v2", **res})

        if solicitud.metodo == "POST" and ruta == "/v2/lista-espera":
            c = solicitud.cuerpo or {}
            franja = FranjaHoraria.desde_texto(c["fecha"], c["inicio"], c["duracion_min"])
            res = self._cu_unirse_espera.ejecutar(c["solicitante"], c["recurso"], franja)
            return RespuestaHTTP(201, {"version": "v2", **res})

        if solicitud.metodo == "POST" and ruta == "/v2/lista-espera/aceptar":
            c = solicitud.cuerpo or {}
            franja = FranjaHoraria.desde_texto(c["fecha"], c["inicio"], c["duracion_min"])
            res = self._cu_aceptar_oferta.ejecutar(c["solicitante"], c["recurso"], franja)
            return RespuestaHTTP(201, {"version": "v2", **res})

        if solicitud.metodo == "POST" and ruta == "/v2/lista-espera/vencimientos":
            vencidas = self._revisar_vencimientos()
            return RespuestaHTTP(200, {"version": "v2", "ofertas_vencidas": vencidas})

        return RespuestaHTTP(404, {"error": f"Endpoint v2 desconocido: {solicitud.metodo} {ruta}"})


class BalanceadorRoundRobin:
    def __init__(self, instancias: list):
        if len(instancias) < 3:
            raise ValueError("Se requieren al menos 3 instancias de API detras del balanceador.")
        self.instancias = list(instancias)
        self._indice = 0
        self._lock = RLock()

    def enviar(self, solicitud: SolicitudHTTP) -> RespuestaHTTP:
        n = len(self.instancias)
        elegida = None
        with self._lock:
            for _ in range(n):
                candidata = self.instancias[self._indice]
                self._indice = (self._indice + 1) % n
                if candidata.health_check():
                    elegida = candidata
                    break
        if elegida is None:
            return RespuestaHTTP(503, {"error": "Ninguna instancia de API supero el health check."})
        return elegida.manejar(solicitud)


class RedInestableSimulada:
    def __init__(self, balanceador: BalanceadorRoundRobin, respuestas_a_perder: int = 0, al_perder_respuesta=None):
        self.balanceador = balanceador
        self.respuestas_a_perder = respuestas_a_perder
        self.al_perder_respuesta = al_perder_respuesta
        self.entregas_al_balanceador = 0

    def enviar(self, solicitud: SolicitudHTTP):
        respuesta = self.balanceador.enviar(solicitud)
        self.entregas_al_balanceador += 1
        if self.respuestas_a_perder > 0:
            self.respuestas_a_perder -= 1
            if self.al_perder_respuesta is not None:
                self.al_perder_respuesta(self.entregas_al_balanceador, respuesta)
            return None
        return respuesta


class ClienteHTTPSimulado:
    def __init__(self, destino, max_intentos: int = 4):
        self.destino = destino
        self.max_intentos = max_intentos

    def enviar(self, metodo: str, ruta: str, query=None, cuerpo=None, cabeceras=None) -> RespuestaHTTP:
        solicitud = SolicitudHTTP(metodo, ruta, query=query, cuerpo=cuerpo, cabeceras=cabeceras)
        for _ in range(self.max_intentos):
            respuesta = self.destino.enviar(solicitud)
            if respuesta is not None:
                return respuesta
        raise TimeoutError("Se agotaron los reintentos de red sin recibir respuesta.")
