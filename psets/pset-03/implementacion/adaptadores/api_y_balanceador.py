from datetime import date, time
from decimal import Decimal
import hashlib
import json
from typing import Dict, List, Optional

from casos_de_uso.puertos import IAlmacenIdempotencia
from casos_de_uso.servicios import ServiciosReservaU
from dominio.entidades import BuilderReservaRecurrente
from dominio.excepciones import ConflictoReservaError, OfertaExpiradaError, RecursoNoEncontradoError, ReglaNegocioError
from dominio.value_objects import Dinero, FranjaHoraria


class ErrorInstanciaCaida(RuntimeError):
    """Simula la caída abrupta de una instancia de aplicación durante una petición."""


class InstanciaAPI:
    """
    Adaptador de entrada REST stateless (/v1/ y /v2/).
    No guarda en self ningún estado de estudiante, reserva ni clave de idempotencia.
    """
    def __init__(self, nombre: str, servicios: ServiciosReservaU, almacen_idemp: IAlmacenIdempotencia):
        self.nombre = nombre
        self.servicios = servicios
        self.almacen_idemp = almacen_idemp
        self.saludable = True
        self.caer_en_siguiente_peticion = False

    def health_check(self) -> bool:
        return self.saludable

    def _hash_cuerpo(self, cuerpo: dict) -> str:
        serializado = json.dumps(cuerpo, sort_keys=True)
        return hashlib.sha256(serializado.encode("utf-8")).hexdigest()

    def _parse_franja_v2(self, body: dict) -> FranjaHoraria:
        fecha = date.fromisoformat(body["fecha"])
        h, m = map(int, body["inicio"].split(":"))
        return FranjaHoraria(fecha=fecha, inicio=time(h, m), duracion_min=int(body["duracion_min"]))

    def _parse_franja_v1(self, body: dict) -> FranjaHoraria:
        fecha = date.fromisoformat(body["fecha"])
        return FranjaHoraria(fecha=fecha, inicio=time(int(body["hora"]), 0), duracion_min=60)

    def manejar_http(self, metodo: str, ruta: str, body: Optional[dict] = None, headers: Optional[dict] = None) -> dict:
        if not self.saludable:
            raise ErrorInstanciaCaida(f"{self.nombre} no está saludable.")

        body = body or {}
        headers = headers or {}
        idemp_key = headers.get("Idempotency-Key")

        try:
            # --- ENDPOINTS DE DISPONIBILIDAD ---
            if metodo == "GET" and ruta in ("/v1/disponibilidad", "/v2/disponibilidad"):
                franja = self._parse_franja_v1(body) if ruta.startswith("/v1/") else self._parse_franja_v2(body)
                res = self.servicios.buscar_disponibilidad(body["nodo_id"], franja)
                return {"status": 200, "instancia": self.nombre, "body": res}

            # --- CREAR RESERVA (/v1/ y /v2/) ---
            if metodo == "POST" and ruta in ("/v1/reservas", "/v2/reservas"):
                if idemp_key:
                    estado_idemp, resp_previa = self.almacen_idemp.consultar(idemp_key, self._hash_cuerpo(body))
                    if estado_idemp == "CONFLICTO_422":
                        return {"status": 422, "instancia": self.nombre, "body": {"error": "Idempotency-Key reutilizada con cuerpo distinto"}}
                    if estado_idemp == "REPETIDA" and resp_previa is not None:
                        return {**resp_previa, "instancia": self.nombre, "idempotente": True}

                franja = self._parse_franja_v1(body) if ruta.startswith("/v1/") else self._parse_franja_v2(body)
                reserva = self.servicios.reservar(
                    recurso_id=body["recurso_id"],
                    solicitante_id=body["solicitante_id"],
                    franja=franja,
                    idempotency_key=idemp_key,
                )

                if self.caer_en_siguiente_peticion:
                    self.caer_en_siguiente_peticion = False
                    self.saludable = False
                    raise ErrorInstanciaCaida(f"{self.nombre} cayó antes de devolver respuesta al cliente.")

                datos_franja = reserva.franja.to_dict_v1() if ruta.startswith("/v1/") else reserva.franja.to_dict_v2()
                respuesta = {
                    "status": 201,
                    "instancia": self.nombre,
                    "body": {
                        "reserva_id": reserva.reserva_id,
                        "recurso_id": reserva.recurso_id,
                        "solicitante_id": reserva.solicitante_id,
                        "estado": reserva.estado.value,
                        **datos_franja,
                    },
                }
                if idemp_key:
                    self.almacen_idemp.registrar(idemp_key, self._hash_cuerpo(body), respuesta)
                return respuesta

            # --- CONSULTAR RESERVA EN FORMATO v1 o v2 ---
            if metodo == "GET" and (ruta.startswith("/v1/reservas/") or ruta.startswith("/v2/reservas/")):
                reserva_id = ruta.split("/")[-1]
                reserva = self.servicios.consultar_reserva(reserva_id)
                datos_franja = reserva.franja.to_dict_v1() if ruta.startswith("/v1/") else reserva.franja.to_dict_v2()
                return {
                    "status": 200,
                    "instancia": self.nombre,
                    "body": {
                        "reserva_id": reserva.reserva_id,
                        "recurso_id": reserva.recurso_id,
                        "solicitante_id": reserva.solicitante_id,
                        "estado": reserva.estado.value,
                        **datos_franja,
                    },
                }

            # --- RESERVA RECURRENTE (/v2/reservas/recurrentes) ---
            if metodo == "POST" and ruta == "/v2/reservas/recurrentes":
                franja = self._parse_franja_v2(body)
                builder = (
                    BuilderReservaRecurrente()
                    .set_obligatorios(body["recurso_id"], franja, body["solicitante_id"], body["sede"])
                    .set_semanas(int(body["semanas"]))
                    .set_equipo(body.get("equipo", ""))
                    .set_notas(body.get("notas", ""))
                )
                creadas = self.servicios.reservar_recurrente(builder)
                return {
                    "status": 201,
                    "instancia": self.nombre,
                    "body": {"reservas_ids": [r.reserva_id for r in creadas]},
                }

            # --- CANCELAR RESERVA ---
            if metodo == "POST" and ruta.endswith("/cancelar"):
                reserva_id = ruta.split("/")[-2]
                res = self.servicios.cancelar(reserva_id, es_admin=bool(body.get("es_admin", False)))
                return {"status": 200, "instancia": self.nombre, "body": res}

            # --- LISTA DE ESPERA Y OFERTAS ---
            if metodo == "POST" and ruta == "/v2/lista-espera":
                franja = self._parse_franja_v2(body)
                res = self.servicios.unirse_lista_espera(body["recurso_id"], body["solicitante_id"], franja)
                return {"status": 201, "instancia": self.nombre, "body": res}

            if metodo == "POST" and ruta.endswith("/aceptar"):
                oferta_id = ruta.split("/")[-2]
                res = self.servicios.aceptar_oferta(body["recurso_id"], oferta_id, body["solicitante_id"])
                return {
                    "status": 200,
                    "instancia": self.nombre,
                    "body": {"reserva_id": res.reserva_id, "estado": res.estado.value},
                }

            # --- COBRO DIRECTO IDEMPOTENTE (/v2/pagos) ---
            if metodo == "POST" and ruta == "/v2/pagos":
                if not idemp_key:
                    return {"status": 400, "instancia": self.nombre, "body": {"error": "Cabecera Idempotency-Key requerida"}}
                estado_idemp, resp_previa = self.almacen_idemp.consultar(idemp_key, self._hash_cuerpo(body))
                if estado_idemp == "CONFLICTO_422":
                    return {"status": 422, "instancia": self.nombre, "body": {"error": "Idempotency-Key con payload distinto"}}
                if estado_idemp == "REPETIDA" and resp_previa is not None:
                    return {**resp_previa, "instancia": self.nombre, "idempotente": True}

                monto = Dinero(Decimal(str(body["monto"])), body.get("moneda", "USD"))
                tx_id = self.servicios.pasarela.cobrar(body["pagador_id"], monto, idemp_key)

                if self.caer_en_siguiente_peticion:
                    self.caer_en_siguiente_peticion = False
                    self.saludable = False
                    raise ErrorInstanciaCaida(f"{self.nombre} cayó antes de devolver respuesta al cliente.")

                respuesta = {
                    "status": 201,
                    "instancia": self.nombre,
                    "body": {"tx_id": tx_id, "monto": str(monto.monto), "moneda": monto.moneda},
                }
                self.almacen_idemp.registrar(idemp_key, self._hash_cuerpo(body), respuesta)
                return respuesta

            return {"status": 404, "instancia": self.nombre, "body": {"error": "Ruta no encontrada"}}

        except ConflictoReservaError as e:
            return {"status": 409, "instancia": self.nombre, "body": {"error": str(e)}}
        except OfertaExpiradaError as e:
            return {"status": 410, "instancia": self.nombre, "body": {"error": str(e)}}
        except RecursoNoEncontradoError as e:
            return {"status": 404, "instancia": self.nombre, "body": {"error": str(e)}}
        except (ReglaNegocioError, ValueError) as e:
            return {"status": 400, "instancia": self.nombre, "body": {"error": str(e)}}


class BalanceadorCarga:
    """Balanceador de carga Round-Robin con health checks sobre instancias stateless."""
    def __init__(self, instancias: List[InstanciaAPI]):
        self.instancias = instancias
        self._indice = 0

    def enviar_http(self, metodo: str, ruta: str, body: Optional[dict] = None, headers: Optional[dict] = None) -> dict:
        total = len(self.instancias)
        for _ in range(total):
            instancia = self.instancias[self._indice % total]
            self._indice += 1
            if instancia.health_check():
                return instancia.manejar_http(metodo, ruta, body, headers)
        return {"status": 503, "instancia": "ninguna", "body": {"error": "Service Unavailable"}}