"""
Herramientas de diagnóstico y observabilidad del agente de cumplimiento.

Cubre tres necesidades operativas que no se ven desde la UI de análisis:

1. **Integridad de la base vectorial.** Un vector store que descifra pero está
   incompleto o tiene vectores degenerados produce un RAG silenciosamente malo:
   el agente responde, pero fundamentado en artículos equivocados.
2. **Latencia por percentiles.** La media esconde la cola. El p75 responde a
   "¿cuánto espera la mayoría de la gente?", que es lo que decide si la demo
   se siente usable.
3. **Exportación de logs.** Para auditar fuera de la app lo que hizo el agente.
"""

import json
import math
import os
import threading
import time
from collections import Counter, deque
from contextlib import contextmanager
from datetime import datetime, timezone

import config
from gemini_client import GeminiClient


# =========================================================================
# Percentiles
# =========================================================================

def percentile(values: list[float], p: float) -> float | None:
    """
    Percentil por **rango más cercano** (nearest-rank), no por interpolación.

    Con interpolación lineal (el default de numpy), el p75 de 5 muestras es un
    número que nunca se observó: un promedio ponderado entre dos mediciones.
    Para reportar latencia se quiere lo contrario — "el 75% de las llamadas
    terminó en X ms o menos" debe referirse a una llamada que realmente ocurrió.

    Definición: percentil p = elemento en la posición ceil(p/100 · n) de la
    lista ordenada, con n = número de muestras.
    """
    if not values:
        return None
    ordenados = sorted(values)
    rango = math.ceil(p / 100 * len(ordenados))
    return ordenados[max(0, rango - 1)]


# =========================================================================
# Medición de latencia
# =========================================================================

class LatencyTracker:
    """
    Registra la duración de las llamadas a la API externa.

    Es un recurso **compartido entre sesiones** a propósito: sólo guarda
    duraciones, nombre de operación y si hubo error — nunca contenido del
    documento ni PII. Compartirlo es seguro y da una muestra suficiente para
    que los percentiles signifiquen algo (con 3 llamadas, un p75 no dice nada).

    Streamlit atiende cada sesión en su propio hilo, así que el acceso va
    protegido por un lock. El deque acotado evita que la memoria crezca sin
    límite, algo que importa con el techo de ~690 MB del plan gratuito.
    """

    def __init__(self, maxlen: int = 500):
        self._muestras: deque = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self.maxlen = maxlen

    def registrar(self, operacion: str, ms: float, ok: bool = True) -> None:
        with self._lock:
            self._muestras.append({
                "operacion": operacion,
                # float() explícito: round(100, 2) sobre un int devuelve int, y
                # el CSV exportado acabaría con "100" en unas filas y "100.0" en
                # otras según el tipo que pasara el llamador.
                "ms": round(float(ms), 2),
                "ok": ok,
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            })

    @contextmanager
    def medir(self, operacion: str):
        """Mide el bloque envuelto. Registra también las llamadas fallidas."""
        inicio = time.perf_counter()
        ok = True
        try:
            yield
        except Exception:
            ok = False
            raise
        finally:
            self.registrar(operacion, (time.perf_counter() - inicio) * 1000, ok)

    def muestras(self, operacion: str | None = None) -> list[dict]:
        with self._lock:
            datos = list(self._muestras)
        if operacion is None:
            return datos
        return [m for m in datos if m["operacion"] == operacion]

    def operaciones(self) -> list[str]:
        return sorted({m["operacion"] for m in self.muestras()})

    def limpiar(self) -> int:
        with self._lock:
            n = len(self._muestras)
            self._muestras.clear()
        return n

    def estadisticas(self, operacion: str | None = None) -> dict:
        """
        Percentiles calculados **sólo sobre llamadas exitosas**: una petición
        que falló a los 50 ms por un 401 no es una latencia rápida, es ruido
        que arrastraría los percentiles hacia abajo.
        """
        muestras = self.muestras(operacion)
        exitosas = [m["ms"] for m in muestras if m["ok"]]
        fallidas = sum(1 for m in muestras if not m["ok"])

        if not exitosas:
            return {
                "operacion": operacion or "todas",
                "n": len(muestras),
                "n_ok": 0,
                "n_error": fallidas,
                "p50": None, "p75": None, "p90": None, "p95": None,
                "min": None, "max": None, "media": None,
            }

        return {
            "operacion": operacion or "todas",
            "n": len(muestras),
            "n_ok": len(exitosas),
            "n_error": fallidas,
            "p50": round(percentile(exitosas, 50), 2),
            "p75": round(percentile(exitosas, 75), 2),
            "p90": round(percentile(exitosas, 90), 2),
            "p95": round(percentile(exitosas, 95), 2),
            "min": round(min(exitosas), 2),
            "max": round(max(exitosas), 2),
            "media": round(sum(exitosas) / len(exitosas), 2),
        }

    def resumen(self) -> list[dict]:
        """Estadísticas globales y desglosadas por operación."""
        filas = [self.estadisticas()]
        filas += [self.estadisticas(op) for op in self.operaciones()]
        return filas


class InstrumentedGeminiClient(GeminiClient):
    """
    Envuelve GeminiClient para cronometrar sus llamadas de red.

    Se implementa como subclase en vez de tocar `gemini_client.py`: ese archivo
    se copia intacto desde el proyecto original vía `sync_from_source.sh`, y
    modificarlo obligaría a portar el cambio a mano en cada sincronización.
    """

    def __init__(self, tracker: LatencyTracker):
        super().__init__()
        self.tracker = tracker

    def get_embedding(self, text: str) -> list[float]:
        with self.tracker.medir("embedding"):
            return super().get_embedding(text)

    def generate_content(self, prompt: str, system_instruction: str = None,
                         temperature: float = 0.1) -> str:
        with self.tracker.medir("generacion"):
            return super().generate_content(prompt, system_instruction, temperature)


# =========================================================================
# Verificación de la base vectorial
# =========================================================================

def verificar_base_vectorial(db, recargar: bool = True) -> dict:
    """
    Comprueba la integridad del vector store cifrado.

    No basta con contar chunks: un almacén puede descifrar correctamente y aun
    así dar un RAG inservible si tiene vectores de norma cero (la similitud de
    coseno los devuelve como 0.0 siempre), dimensiones mezcladas, o textos
    vacíos ocupando lugar en el top-k.
    """
    resultado = {
        "archivo": str(config.KB_PATH),
        "existe": os.path.exists(config.KB_PATH),
        "bytes": None,
        "descifrado_ok": False,
        "error": None,
        "total_chunks": 0,
        "por_fuente": {},
        "dimensiones": {},
        "dimension_consistente": None,
        "vectores_degenerados": 0,
        "textos_vacios": 0,
        "textos_duplicados": 0,
        "problemas": [],
    }

    if not resultado["existe"]:
        resultado["problemas"].append("El archivo del vector store no existe.")
        return resultado

    resultado["bytes"] = os.path.getsize(config.KB_PATH)

    try:
        if recargar or not db.entries:
            db.load()
        resultado["descifrado_ok"] = True
    except Exception as e:
        resultado["error"] = f"{type(e).__name__}: {e}"
        resultado["problemas"].append(
            "Falló el descifrado AES-256-GCM. Suele indicar que DB_ENCRYPTION_KEY "
            "no coincide con la clave usada al indexar, o que el archivo está corrupto."
        )
        return resultado

    entradas = db.entries
    resultado["total_chunks"] = len(entradas)

    if not entradas:
        resultado["problemas"].append(
            "El vector store descifra pero está vacío. Ejecuta populate_kb.py para indexarlo."
        )
        return resultado

    resultado["por_fuente"] = dict(Counter(e.get("source", "(sin fuente)") for e in entradas))

    dims = Counter(len(e.get("embedding") or []) for e in entradas)
    resultado["dimensiones"] = dict(dims)
    resultado["dimension_consistente"] = len(dims) == 1

    if not resultado["dimension_consistente"]:
        resultado["problemas"].append(
            f"Dimensiones de embedding mezcladas: {dict(dims)}. La similitud de coseno "
            "entre vectores de distinta longitud no es comparable."
        )

    for e in entradas:
        emb = e.get("embedding") or []
        # Norma cero: la similitud de coseno devuelve 0.0 para este chunk
        # siempre, así que nunca puede ser recuperado por el RAG.
        if not emb or not any(emb):
            resultado["vectores_degenerados"] += 1
        if not (e.get("text") or "").strip():
            resultado["textos_vacios"] += 1

    textos = Counter((e.get("text") or "").strip() for e in entradas)
    resultado["textos_duplicados"] = sum(n - 1 for n in textos.values() if n > 1)

    if resultado["vectores_degenerados"]:
        resultado["problemas"].append(
            f"{resultado['vectores_degenerados']} chunk(s) con vector de norma cero: "
            "el RAG nunca podrá recuperarlos."
        )
    if resultado["textos_vacios"]:
        resultado["problemas"].append(
            f"{resultado['textos_vacios']} chunk(s) con texto vacío."
        )
    if resultado["textos_duplicados"]:
        resultado["problemas"].append(
            f"{resultado['textos_duplicados']} chunk(s) duplicados: ocupan lugar en el "
            "top-k y desplazan artículos distintos que sí aportarían contexto."
        )

    return resultado


# =========================================================================
# Exportación
# =========================================================================

def leer_log_escalacion() -> tuple[str, int]:
    """Devuelve el contenido del log de escalación humana y su tamaño en bytes."""
    ruta = config.ESCALATION_LOG_PATH
    if not os.path.exists(ruta):
        return "", 0
    with open(ruta, "r", encoding="utf-8") as f:
        contenido = f.read()
    return contenido, os.path.getsize(ruta)


def construir_reporte_diagnostico(db, tracker: LatencyTracker,
                                  eventos_sesion: list[dict] | None = None) -> dict:
    """
    Arma el reporte exportable en JSON.

    Deliberadamente **no incluye texto de documentos ni mapeos de anonimización**:
    es un artefacto operativo pensado para compartirse, y la PII no debe salir
    de la sesión que la generó.
    """
    return {
        "generado_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "entorno": {
            "nombre": config.ENV_NAME,
            "public_demo": config.PUBLIC_DEMO,
            "allow_kb_writes": config.ALLOW_KB_WRITES,
            "log_raw_input": config.LOG_RAW_INPUT,
            "modelo_llm": config.GEMINI_MODEL,
            "modelo_embeddings": config.EMBEDDING_MODEL,
        },
        "base_vectorial": verificar_base_vectorial(db),
        "latencia_ms": tracker.resumen(),
        "muestras_latencia": tracker.muestras(),
        "eventos_sesion": eventos_sesion or [],
    }


def reporte_a_json(reporte: dict) -> str:
    return json.dumps(reporte, indent=2, ensure_ascii=False)


def latencia_a_csv(tracker: LatencyTracker) -> str:
    """Muestras crudas en CSV, para analizarlas fuera de la app."""
    lineas = ["timestamp_utc,operacion,duracion_ms,ok"]
    for m in tracker.muestras():
        lineas.append(f"{m['ts']},{m['operacion']},{m['ms']},{int(m['ok'])}")
    return "\n".join(lineas) + "\n"
