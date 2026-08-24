import json

import pytest

from knowledge_base import EncryptedVectorStore
from observability import (
    LatencyTracker,
    construir_reporte_diagnostico,
    latencia_a_csv,
    percentile,
    reporte_a_json,
    verificar_base_vectorial,
)


# ---------------------------------------------------------------- percentiles

def test_percentile_nearest_rank_devuelve_valor_observado():
    # Con interpolación lineal el p75 de esta muestra sería 40.0 (un valor que
    # nunca se midió). Nearest-rank debe devolver una observación real.
    valores = [10, 20, 30, 50]
    assert percentile(valores, 75) == 30
    assert percentile(valores, 75) in valores


def test_percentile_casos_limite():
    assert percentile([], 75) is None
    assert percentile([42], 75) == 42
    assert percentile([1, 2, 3, 4], 100) == 4
    assert percentile([1, 2, 3, 4], 50) == 2


def test_percentile_ordena_entrada_desordenada():
    assert percentile([50, 10, 30, 20], 75) == 30


# ------------------------------------------------------------------- tracker

def test_tracker_registra_y_calcula():
    t = LatencyTracker()
    for ms in (100, 200, 300, 400):
        t.registrar("embedding", ms)

    s = t.estadisticas("embedding")
    assert s["n"] == 4 and s["n_ok"] == 4 and s["n_error"] == 0
    assert s["p50"] == 200 and s["p75"] == 300
    assert s["min"] == 100 and s["max"] == 400 and s["media"] == 250


def test_tracker_excluye_fallos_de_los_percentiles():
    t = LatencyTracker()
    for ms in (100, 200, 300, 400):
        t.registrar("embedding", ms, ok=True)
    # Un 401 que falla en 5 ms no es "latencia rápida": no debe bajar el p75.
    t.registrar("embedding", 5, ok=False)

    s = t.estadisticas("embedding")
    assert s["n"] == 5, "la muestra fallida sigue contándose"
    assert s["n_ok"] == 4 and s["n_error"] == 1
    assert s["min"] == 100, "el fallo de 5 ms no debe aparecer como mínimo"
    assert s["p75"] == 300


def test_tracker_separa_operaciones():
    t = LatencyTracker()
    t.registrar("embedding", 100)
    t.registrar("generacion", 900)

    assert t.operaciones() == ["embedding", "generacion"]
    assert t.estadisticas("embedding")["p75"] == 100
    assert t.estadisticas("generacion")["p75"] == 900
    assert t.estadisticas()["n"] == 2, "sin filtro agrega todas las operaciones"


def test_tracker_measure_registra_incluso_si_hay_excepcion():
    t = LatencyTracker()
    with pytest.raises(ValueError):
        with t.medir("generacion"):
            raise ValueError("fallo de API")

    muestras = t.muestras("generacion")
    assert len(muestras) == 1 and muestras[0]["ok"] is False


def test_tracker_acotado_no_crece_sin_limite():
    t = LatencyTracker(maxlen=10)
    for i in range(100):
        t.registrar("embedding", i)
    assert len(t.muestras()) == 10, "el deque debe descartar las más viejas"


def test_tracker_sin_muestras_no_revienta():
    s = LatencyTracker().estadisticas()
    assert s["n"] == 0 and s["p75"] is None


def test_tracker_limpiar():
    t = LatencyTracker()
    t.registrar("embedding", 100)
    assert t.limpiar() == 1
    assert t.muestras() == []


# ------------------------------------------------- verificación base vectorial

def _store(tmp_path, entradas):
    db = EncryptedVectorStore(db_path=str(tmp_path / "kb.enc"),
                              encryption_key=b"12345678901234567890123456789012")
    db.entries = entradas
    return db


def test_verificacion_cuenta_chunks_y_fuentes(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "KB_PATH", tmp_path / "kb.enc")
    db = _store(tmp_path, [
        {"text": "Artículo 9", "source": "LFPDPPP", "embedding": [1.0, 0.0]},
        {"text": "Artículo 37", "source": "LFPDPPP", "embedding": [0.0, 1.0]},
        {"text": "Artículo 16", "source": "LGPDPPSO", "embedding": [1.0, 1.0]},
    ])
    db.save()

    r = verificar_base_vectorial(db, recargar=False)
    assert r["descifrado_ok"] and r["total_chunks"] == 3
    assert r["por_fuente"] == {"LFPDPPP": 2, "LGPDPPSO": 1}
    assert r["dimension_consistente"] is True
    assert r["problemas"] == []


def test_verificacion_detecta_vector_degenerado(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "KB_PATH", tmp_path / "kb.enc")
    db = _store(tmp_path, [
        {"text": "Artículo bueno", "source": "LFPDPPP", "embedding": [1.0, 0.0]},
        # Norma cero: la similitud de coseno lo devuelve como 0.0 siempre,
        # así que el RAG nunca puede recuperarlo.
        {"text": "Artículo inalcanzable", "source": "LFPDPPP", "embedding": [0.0, 0.0]},
    ])
    db.save()

    r = verificar_base_vectorial(db, recargar=False)
    assert r["vectores_degenerados"] == 1
    assert any("norma cero" in p for p in r["problemas"])


def test_verificacion_detecta_dimension_mixta_y_duplicados(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "KB_PATH", tmp_path / "kb.enc")
    db = _store(tmp_path, [
        {"text": "repetido", "source": "LFPDPPP", "embedding": [1.0, 0.0]},
        {"text": "repetido", "source": "LFPDPPP", "embedding": [1.0, 0.0, 0.5]},
        {"text": "   ", "source": "LFPDPPP", "embedding": [0.2, 0.3]},
    ])
    db.save()

    r = verificar_base_vectorial(db, recargar=False)
    assert r["dimension_consistente"] is False
    assert r["textos_duplicados"] == 1
    assert r["textos_vacios"] == 1
    assert len(r["problemas"]) >= 3


def test_verificacion_reporta_archivo_ausente(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "KB_PATH", tmp_path / "no-existe.enc")
    r = verificar_base_vectorial(EncryptedVectorStore(db_path=str(tmp_path / "no-existe.enc")))
    assert r["existe"] is False and r["problemas"]


# ---------------------------------------------------------------- exportación

def test_reporte_es_json_valido_y_sin_contenido_de_documentos(tmp_path, monkeypatch):
    import config
    monkeypatch.setattr(config, "KB_PATH", tmp_path / "kb.enc")
    db = _store(tmp_path, [{"text": "Artículo 9", "source": "LFPDPPP", "embedding": [1.0]}])
    db.save()

    t = LatencyTracker()
    t.registrar("embedding", 120)
    eventos = [{"ts": "2026-08-22T00:00:00+00:00", "documento": "contrato.txt",
                "caracteres": 2010, "duracion_total_ms": 1500,
                "pii_detectada": 6, "leyes_recuperadas": ["LFPDPPP"]}]

    crudo = reporte_a_json(construir_reporte_diagnostico(db, t, eventos))
    datos = json.loads(crudo)

    assert datos["base_vectorial"]["total_chunks"] == 1
    assert datos["latencia_ms"][0]["p75"] == 120
    assert datos["eventos_sesion"][0]["caracteres"] == 2010
    # El reporte se comparte: no debe arrastrar PII ni mapeos de anonimización.
    assert "NOMBRE_1" not in crudo and "mappings" not in crudo


def test_csv_de_latencia_tiene_cabecera_y_una_fila_por_muestra():
    t = LatencyTracker()
    t.registrar("embedding", 100)
    t.registrar("generacion", 900, ok=False)

    lineas = latencia_a_csv(t).strip().splitlines()
    assert lineas[0] == "timestamp_utc,operacion,duracion_ms,ok"
    assert len(lineas) == 3
    assert lineas[1].endswith("embedding,100.0,1")
    assert lineas[2].endswith("generacion,900.0,0")
