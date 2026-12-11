from collections import deque
import threading
from typing import Deque, Dict, List, Tuple
import uuid

from casos_de_uso.puertos import IColaMensajes, IPasarelaPagos, SedeFactory
from dominio.value_objects import Dinero


class ColaMensajesSimulada(IColaMensajes):
    """Broker de mensajería desacoplado con soporte de ACK y Dead Letter Queue (DLQ)."""
    def __init__(self):
        self._lock = threading.Lock()
        self.colas: Dict[str, Deque[dict]] = {
            "notificaciones": deque(),
            "pagos": deque(),
        }
        self.dlq: List[dict] = []

    def publicar(self, topico: str, payload: dict) -> None:
        with self._lock:
            mensaje = {"id": f"msg-{uuid.uuid4().hex[:6]}", "intentos": 0, "payload": payload}
            self.colas.setdefault(topico, deque()).append(mensaje)

    def tomar(self, topico: str):
        with self._lock:
            cola = self.colas.get(topico)
            if not cola:
                return None
            return cola[0]  # Peek: solo se elimina tras ACK explícito

    def confirmar_ack(self, topico: str) -> None:
        with self._lock:
            if self.colas.get(topico):
                self.colas[topico].popleft()

    def registrar_fallo(self, topico: str, max_intentos: int = 3) -> str:
        with self._lock:
            msg = self.colas[topico][0]
            msg["intentos"] += 1
            if msg["intentos"] >= max_intentos:
                fallido = self.colas[topico].popleft()
                self.dlq.append(fallido)
                return "MOVIDO_A_DLQ"
            return f"REINTENTO_{msg['intentos']}"


class WorkerNotificaciones:
    """Consumidor de ColaNotificaciones: reintenta hasta 3 veces antes de mover a DLQ."""
    def __init__(self, cola: ColaMensajesSimulada, sedes: Dict[str, SedeFactory]):
        self.cola = cola
        self.sedes = sedes

    def procesar_pendientes(self) -> List[str]:
        resultados = []
        while True:
            msg = self.cola.tomar("notificaciones")
            if msg is None:
                break
            payload = msg["payload"]
            notificador = self.sedes[payload["sede"]].crear_notificador()
            try:
                notificador.enviar(payload["destinatario"], payload["mensaje"])
                self.cola.confirmar_ack("notificaciones")
                resultados.append("ENVIADO")
            except Exception as err:
                estado = self.cola.registrar_fallo("notificaciones", max_intentos=3)
                resultados.append(f"{estado} ({err})")
                if estado != "MOVIDO_A_DLQ":
                    break  # Espera al siguiente ciclo de reintento
        return resultados


class WorkerPagos:
    """Consumidor del Contexto de Pagos que procesa reembolsos o retenciones vía cola."""
    def __init__(self, cola: ColaMensajesSimulada, servicio_uso):
        self.cola = cola
        self.servicio_uso = servicio_uso

    def procesar_pendientes(self) -> List[dict]:
        procesados = []
        while True:
            msg = self.cola.tomar("pagos")
            if msg is None:
                break
            payload = msg["payload"]
            garantia = self.servicio_uso.procesar_evento_pago(
                payload["reserva_id"], payload["estado_final"]
            )
            self.cola.confirmar_ack("pagos")
            procesados.append(
                {
                    "reserva_id": payload["reserva_id"],
                    "estado_garantia": garantia.estado.value if garantia else "EXENTA",
                }
            )
        return procesados


class PasarelaPagosSimulada(IPasarelaPagos):
    """
    Simulador de pasarela financiera con idempotencia por clave y simulación de pérdida de respuesta.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self.cargos_efectuados: List[dict] = []
        self.reembolsos_efectuados: List[dict] = []
        self._tx_por_clave: Dict[str, Tuple[Dinero, str]] = {}
        self.perdidas_respuesta_pendientes = 0

    def cobrar(self, pagador_id: str, monto: Dinero, idempotency_key: str) -> str:
        with self._lock:
            if idempotency_key in self._tx_por_clave:
                monto_previo, tx_id = self._tx_por_clave[idempotency_key]
                if monto_previo != monto:
                    raise ValueError("Conflicto 422 en pasarela: mismo Idempotency-Key con distinto monto.")
            else:
                tx_id = f"tx-{uuid.uuid4().hex[:8]}"
                self._tx_por_clave[idempotency_key] = (monto, tx_id)
                self.cargos_efectuados.append(
                    {"tx_id": tx_id, "pagador_id": pagador_id, "monto": str(monto.monto), "key": idempotency_key}
                )

            # Simula el incidente de Finanzas: el cargo ya ocurrió, pero la respuesta se pierde en la red
            if self.perdidas_respuesta_pendientes > 0:
                self.perdidas_respuesta_pendientes -= 1
                raise TimeoutError("Timeout de red: respuesta de pasarela perdida tras procesar el cargo.")

            return tx_id

    def reembolsar(self, transaccion_id: str, monto: Dinero) -> str:
        with self._lock:
            ref_id = f"ref-{uuid.uuid4().hex[:8]}"
            self.reembolsos_efectuados.append(
                {"reembolso_id": ref_id, "tx_id": transaccion_id, "monto": str(monto.monto)}
            )
            return ref_id