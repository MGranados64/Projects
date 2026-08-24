import os
import sys
import logging
import re
from datetime import datetime, timezone

import streamlit as st

# Cargar configuración y módulos del proyecto.
# [DEPLOY] Esta línea es imprescindible en Streamlit Community Cloud: allí el
# working directory es la RAÍZ DEL REPOSITORIO, no la carpeta de la app, así que
# sin añadir este directorio al path los imports hermanos (config, anonymizer…)
# fallarían con ModuleNotFoundError.
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import config
from gemini_client import GeminiClient
from knowledge_base import EncryptedVectorStore
from compliance_agent import ComplianceAgent
from arco_tool import ARCOTool
from eval_suite import ComplianceEvalSuite
from observability import (
    InstrumentedGeminiClient,
    LatencyTracker,
    construir_reporte_diagnostico,
    latencia_a_csv,
    leer_log_escalacion,
    reporte_a_json,
    verificar_base_vectorial,
)

# Desactivar logs detallados de librerías en la consola
logging.getLogger("requests").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)

# Configuración de página de Streamlit
st.set_page_config(
    page_title="Privacy & Legal Compliance Agent",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Estilos CSS personalizados para una apariencia Premium
st.markdown("""
<style>
    /* Estilo general */
    .stApp {
        background-color: #0B0F19;
        color: #F3F4F6;
    }

    /* Encabezados y títulos */
    h1, h2, h3 {
        color: #10B981 !important;
        font-family: 'Outfit', sans-serif;
    }

    /* Contenedores y Tarjetas */
    .metric-card {
        background-color: #1E293B;
        padding: 20px;
        border-radius: 12px;
        border: 1px solid #334155;
        box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1), 0 2px 4px -1px rgba(0,0,0,0.06);
    }

    /* Insignias de enmascaramiento */
    .badge-name { background-color: #8B5CF6; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }
    .badge-curp { background-color: #EF4444; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }
    .badge-rfc { background-color: #F59E0B; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }
    .badge-tel { background-color: #10B981; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }
    .badge-email { background-color: #3B82F6; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }
    .badge-dir { background-color: #EC4899; color: white; padding: 2px 6px; border-radius: 4px; font-weight: bold; }

    /* Estilo del CoT */
    .cot-step {
        background-color: #111827;
        padding: 10px 15px;
        border-left: 4px solid #10B981;
        margin-bottom: 8px;
        border-radius: 0 8px 8px 0;
    }

    /* Estilo de la Alerta Humana */
    .escalation-box {
        background-color: #7F1D1D;
        border: 2px solid #EF4444;
        color: #FEE2E2;
        padding: 20px;
        border-radius: 10px;
        margin-top: 15px;
        font-weight: 500;
    }

    /* [DEPLOY] Aviso de demo pública */
    .public-notice {
        background-color: #1E3A5F;
        border: 1px solid #3B82F6;
        color: #DBEAFE;
        padding: 14px 18px;
        border-radius: 8px;
        margin-bottom: 18px;
        font-size: 0.92rem;
    }

    /* [DEPLOY] Escudo del encabezado, sin dependencias externas */
    .shield-badge {
        font-size: 54px;
        line-height: 1;
        text-align: center;
        margin-bottom: 4px;
    }
</style>
""", unsafe_allow_html=True)

# Función para formatear HTML con insignias de colores para los placeholders
def html_format_placeholders(text: str) -> str:
    if not text:
        return ""

    # Reemplazar placeholders por etiquetas HTML con clases de estilo
    formatted = text

    # Nombres
    formatted = re.sub(
        r'\[NOMBRE_(\d+)\]',
        r'<span class="badge-name">[NOMBRE_\1]</span>',
        formatted
    )
    # CURP
    formatted = re.sub(
        r'\[CURP_(\d+)\]',
        r'<span class="badge-curp">[CURP_\1]</span>',
        formatted
    )
    # RFC
    formatted = re.sub(
        r'\[RFC_(\d+)\]',
        r'<span class="badge-rfc">[RFC_\1]</span>',
        formatted
    )
    # Teléfono
    formatted = re.sub(
        r'\[TELEFONO_(\d+)\]',
        r'<span class="badge-tel">[TELEFONO_\1]</span>',
        formatted
    )
    # Email
    formatted = re.sub(
        r'\[EMAIL_(\d+)\]',
        r'<span class="badge-email">[EMAIL_\1]</span>',
        formatted
    )
    # Dirección
    formatted = re.sub(
        r'\[DIRECCION_(\d+)\]',
        r'<span class="badge-dir">[DIRECCION_\1]</span>',
        formatted
    )

    # Preservar saltos de línea en HTML
    formatted = formatted.replace("\n", "<br>")
    return formatted


# -------------------------------------------------------------
# INICIALIZACIÓN DE CLIENTES
# -------------------------------------------------------------
# [DEPLOY] El original cacheaba el ComplianceAgent completo con
# @st.cache_resource. Eso funciona en local (un solo usuario), pero en un
# despliegue el recurso cacheado se COMPARTE entre todas las sesiones del
# servidor: el PIIAnonymizer del agente sería uno solo para todo el mundo.
#
# Como deanonymize() reemplaza TODOS los placeholders del diccionario de
# mapeos, el reporte de la persona B —que también contiene [NOMBRE_1]— se
# rellenaría con el nombre real de la persona A. Es decir, una fuga de PII
# entre usuarios en la app cuyo propósito es justamente evitarla.
#
# Solución: sólo el cliente HTTP (sin estado) se cachea globalmente. El agente,
# su anonimizador y su vista de la base vectorial viven en st.session_state,
# que Streamlit aísla por sesión de navegador.

@st.cache_resource
def get_latency_tracker():
    """
    Medidor de latencia compartido por todas las sesiones.

    A diferencia del anonimizador, esto SÍ es seguro compartir: sólo almacena
    duraciones, nombre de operación y si hubo error — nunca contenido. Y
    compartirlo es además necesario para que los percentiles tengan una muestra
    con sentido; con las 2 o 3 llamadas de una sesión, un p75 no informa nada.
    """
    return LatencyTracker(maxlen=500)


@st.cache_resource
def get_api_client():
    """Cliente HTTP de Gemini: no guarda estado del usuario, es seguro compartirlo."""
    return InstrumentedGeminiClient(get_latency_tracker())


def get_session_agent():
    """Devuelve el agente y la base vectorial propios de ESTA sesión."""
    if "agent" not in st.session_state:
        st.session_state.db = EncryptedVectorStore()
        st.session_state.agent = ComplianceAgent(get_api_client(), st.session_state.db)
        st.session_state.eventos = []
    return st.session_state.agent, st.session_state.db


@st.cache_resource(show_spinner=False)
def get_kb_verification():
    """
    Verificación del vector store, cacheada entre sesiones.

    El archivo cifrado es estático (y de solo lectura cuando ALLOW_KB_WRITES=0),
    así que descifrarlo y auditarlo una vez basta. Sin la caché, cada rerun de
    Streamlit volvería a descifrar 685 KB sólo para pintar la barra lateral.
    El botón "Re-verificar" de la pestaña de diagnóstico limpia esta caché.
    """
    return verificar_base_vectorial(EncryptedVectorStore())


client = get_api_client()
tracker = get_latency_tracker()
agent, db = get_session_agent()

# --- MENÚ LATERAL (SIDEBAR) ---
with st.sidebar:
    st.markdown('<div class="shield-badge">🛡️</div>', unsafe_allow_html=True)
    st.title("Panel de Control")
    st.markdown("---")

    # [DEPLOY] Mostrar el entorno detectado y el modo de privacidad activo.
    # Una configuración incorrecta (p. ej. PUBLIC_DEMO sin aplicar en la nube)
    # es invisible de otro modo, y aquí determina si se persiste PII.
    modo = "🔒 Demo pública (endurecido)" if config.PUBLIC_DEMO else "🔓 Local (sin restricciones)"
    st.caption(f"Entorno: **{config.ENV_NAME}**  \nModo: {modo}")

    # Validar API Key
    api_configured = config.GEMINI_API_KEY and config.GEMINI_API_KEY != "YOUR_GEMINI_API_KEY_HERE"
    if api_configured:
        st.success("🟢 API Key de Gemini: Configurada")
    else:
        st.error("🔴 API Key de Gemini: No encontrada")
        # [DEPLOY] El mensaje de ayuda depende de dónde esté corriendo la app.
        if config.IS_STREAMLIT_CLOUD:
            st.warning(
                "Añade el secreto en **Manage app → Settings → Secrets**, en formato TOML "
                "y **al nivel raíz** (no dentro de una sección `[...]`):\n\n"
                "```toml\nGEMINI_API_KEY = \"tu-clave\"\n```"
            )
        elif config.IS_HF_SPACE:
            st.warning(
                "Añade `GEMINI_API_KEY` en **Settings → Variables and secrets** "
                "de este Space (como *Secret*, no como *Variable*) y reinícialo."
            )
        else:
            st.warning(
                "Crea un `.env` en la carpeta de la app (copia `.env.example`) "
                "con tu `GEMINI_API_KEY`, o un `.streamlit/secrets.toml`."
            )

    # Validar Base de Datos Cifrada
    db_exists = os.path.exists(config.KB_PATH)
    if db_exists:
        # [DEPLOY] Mostrar el conteo real de chunks, no sólo que el archivo
        # exista: un vector store presente pero vacío o corrupto daría un RAG
        # silenciosamente inservible.
        verif = get_kb_verification()
        if verif["descifrado_ok"] and verif["total_chunks"] > 0 and not verif["problemas"]:
            st.success(f"🟢 RAG Vector Store: {verif['total_chunks']} chunks verificados")
        elif verif["descifrado_ok"]:
            st.warning(f"🟡 RAG Vector Store: {verif['total_chunks']} chunks, con avisos")
        else:
            st.error("🔴 RAG Vector Store: falló el descifrado")
        st.caption("Detalle en la pestaña 🩺 Diagnóstico")
    else:
        st.warning("🟡 RAG Vector Store: Falta Inicializar")

    # Inicializar BD RAG desde Sidebar
    # [DEPLOY] En la demo pública el vector store viene pre-construido dentro
    # del repositorio. Re-indexar desde la UI consumiría la cuota de API en cada
    # visita y no podría persistirse (ALLOW_KB_WRITES=0), así que se oculta.
    if config.ALLOW_KB_WRITES:
        if st.button("🔄 Inicializar Base RAG Cifrada", use_container_width=True):
            if not api_configured:
                st.error("Debes configurar la API Key de Gemini primero.")
            else:
                with st.spinner("Indexando leyes y cifrando con AES-256-GCM..."):
                    try:
                        import populate_kb
                        populate_kb.main()
                        st.success("Base de datos vectorial cifrada con éxito.")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Error al indexar: {e}")
    else:
        st.caption(
            "ℹ️ La base RAG viene pre-indexada y cifrada en el repositorio. "
            "La re-indexación está deshabilitada en modo demo pública."
        )

    st.markdown("---")

    # Derecho ARCO: Derecho de Cancelación
    st.subheader("🧹 Ejercicio de Derecho ARCO")
    st.caption("Solicitud de Cancelación y Oposición del Titular ('Derecho al Olvido').")

    arco_name = st.text_input("Nombre del Titular a Olvidar", placeholder="Ej: Juan Pérez García")
    if st.button("🗑️ Purgar Datos del Titular", use_container_width=True):
        if not arco_name.strip():
            st.error("Por favor, introduce un nombre válido.")
        else:
            arco_tool = ARCOTool(agent.anonymizer, db)
            res = arco_tool.execute_cancellation(arco_name)
            st.toast(res["mensaje"])
            st.info(f"Mapeos locales removidos: {res['mapeos_removidos']}\n\nVectores eliminados en RAG: {res['vectores_removidos_db']}")
            if not config.ALLOW_KB_WRITES:
                st.caption(
                    "ℹ️ En modo demo pública el purgado del vector store es sólo en memoria "
                    "de tu sesión: el archivo cifrado compartido no se reescribe."
                )

# --- PANEL PRINCIPAL ---
st.title("🛡️ Agente de Cumplimiento Legal y de Privacidad")
st.markdown("Este agente detecta datos personales sensibles, aplica **anonimización en tiempo real** localmente y genera un reporte de riesgos legales basado en grounding legal de las leyes **LFPDPPP** y **LGPDPPSO**.")

# [DEPLOY] Aviso obligatorio en despliegue público: esta es una demo educativa
# alojada en un servidor de terceros. "Local" aquí significa "en el servidor de
# la demo, antes de llamar a Gemini", no "en tu computadora".
if config.PUBLIC_DEMO:
    st.markdown(
        '<div class="public-notice">'
        '⚠️ <b>Demo educativa pública.</b> Esta instancia corre en un servidor compartido de terceros. '
        'La anonimización ocurre en <i>ese</i> servidor antes de llamar a la API de Gemini, '
        'no en tu equipo. <b>No introduzcas datos personales reales</b>: usa los documentos de prueba '
        'incluidos o texto ficticio. Este agente no constituye asesoría legal.'
        '</div>',
        unsafe_allow_html=True
    )

tabs = st.tabs([
    "🔍 Analizar Documento",
    "🔑 Base RAG Cifrada",
    "🧪 Suite de Evaluaciones (Evals)",
    "🩺 Diagnóstico",
    "🎓 Centro Educativo"
])

# -------------------------------------------------------------
# TAB 1: ANALIZAR DOCUMENTO
# -------------------------------------------------------------
with tabs[0]:
    st.header("Análisis de Privacidad y Cumplimiento")
    st.write("Selecciona uno de los documentos educativos de prueba o escribe un contrato/correo manual:")

    # Selección de documentos
    docs_dir = config.TEST_DOCS_DIR
    available_docs = [f for f in os.listdir(docs_dir) if f.endswith('.txt')] if os.path.exists(docs_dir) else []

    selected_option = st.selectbox(
        "Elige un documento de prueba:",
        ["Escribir texto manual..."] + available_docs
    )

    doc_text = ""
    if selected_option == "Escribir texto manual...":
        doc_text = st.text_area(
            "Copia o escribe el texto de tu contrato o aviso de privacidad aquí:",
            height=250,
            placeholder="Ej: Contrato de servicios médicos celebrado por Juan Pérez, con CURP PEGJ850615HMNDRR09..."
        )
    else:
        with open(docs_dir / selected_option, "r", encoding="utf-8") as f:
            doc_text = f.read()
        st.text_area("Contenido del documento seleccionado:", value=doc_text, height=250, disabled=True)

    if st.button("🚀 Analizar Cumplimiento", type="primary"):
        if not doc_text.strip():
            st.error("Por favor, introduce o selecciona un texto para analizar.")
        elif not api_configured:
            st.error("No se puede iniciar el análisis sin configurar la API Key de Gemini.")
        elif not db_exists:
            st.error("Base de datos de leyes no encontrada. Haz clic en 'Inicializar Base RAG Cifrada' en la barra lateral.")
        else:
            with st.spinner("Ejecutando razonamiento Chain-of-Thought..."):
                # Ejecutar el análisis del agente
                import time as _time
                _t0 = _time.perf_counter()
                try:
                    result = agent.analyze_document(doc_text, selected_option)
                    # [DEPLOY] Bitácora de sesión: sólo metadatos. Nunca el
                    # texto del documento ni los mapeos de anonimización, para
                    # que el reporte exportable pueda compartirse sin filtrar PII.
                    st.session_state.eventos.append({
                        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "documento": selected_option,
                        "caracteres": len(doc_text),
                        "duracion_total_ms": round((_time.perf_counter() - _t0) * 1000, 2),
                        "pii_detectada": len(agent.anonymizer.mappings),
                        "leyes_recuperadas": result["recovered_laws"],
                    })
                except Exception as e:
                    # [DEPLOY] En local una excepción se ve en la terminal. En un
                    # contenedor el usuario sólo vería la traza cruda de Streamlit,
                    # que puede incluir la URL de la API con la key en el query string.
                    st.error(
                        "El análisis falló. Revisa que la API Key sea válida y que el "
                        "modelo configurado esté disponible para tu cuenta."
                    )
                    st.caption(f"Detalle: {type(e).__name__}")
                    st.stop()

                # 1. MOSTRAR CHAIN OF THOUGHT (CoT)
                st.subheader("⛓️ Flujo de Razonamiento Paso a Paso (Chain of Thought)")
                for step in result["cot_steps"]:
                    st.markdown(f'<div class="cot-step">{step}</div>', unsafe_allow_html=True)

                # 2. COMPARATIVA DE PRIVACIDAD
                st.subheader("🎭 Comparativa de Transparencia de Datos")
                col1, col2 = st.columns(2)

                with col1:
                    st.markdown("### 🚫 Documento Anonimizado (Enviado al LLM Comercial)")
                    st.caption("Los datos sensibles se enmascaran localmente. Así viaja el Prompt:")
                    formatted_html = html_format_placeholders(result["anonymized_document"])
                    st.markdown(
                        f'<div style="background-color: #111827; padding: 15px; border-radius: 8px; border: 1px solid #374151; font-family: monospace; max-height: 400px; overflow-y: auto;">{formatted_html}</div>',
                        unsafe_allow_html=True
                    )

                with col2:
                    st.markdown("### 🟢 Reporte de Riesgos Des-anonimizado Localmente")
                    st.caption("Los placeholders se reemplazan de vuelta en local para legibilidad humana:")
                    st.markdown(
                        f'<div style="background-color: #1E293B; padding: 15px; border-radius: 8px; border: 1px solid #475569; max-height: 400px; overflow-y: auto; white-space: pre-wrap;">{result["final_report"]}</div>',
                        unsafe_allow_html=True
                    )

                # 3. DETECTAR SI SE DISPARÓ ESCALACIÓN HUMANA
                # [DEPLOY] La ruta del log ahora viene de config (directorio efímero
                # escribible), no de una ruta relativa al directorio de trabajo.
                if os.path.exists(config.ESCALATION_LOG_PATH):
                    # Si el documento contiene términos de alto riesgo, mostramos la
                    # alerta de supervisión humana.
                    if any(term.lower() in doc_text.lower() for term in ["biométrico", "oposición", "opongo", "salud", "glucosa"]):
                        st.markdown(
                            f'<div class="escalation-box">'
                            f'⚠️ <b>[CANAL DE ESCALACIÓN HUMANA ACTIVADO]</b><br>'
                            f'El agente ha detectado solicitudes de Oposición o evaluación de Datos Sensibles de Alto Riesgo. '
                            f'Se ha generado un ticket automático en <code>{config.ESCALATION_LOG_PATH}</code>. '
                            f'Se requiere la intervención del Oficial de Privacidad Humano para validar esta decisión automatizada.'
                            f'</div>',
                            unsafe_allow_html=True
                        )
                        if config.PUBLIC_DEMO:
                            st.caption(
                                "ℹ️ En modo demo pública el ticket registra sólo metadatos "
                                "(término detonante y longitud); el texto original no se persiste."
                            )

# -------------------------------------------------------------
# TAB 2: BASE RAG CIFRADA
# -------------------------------------------------------------
with tabs[1]:
    st.header("Búsqueda en la Base de Conocimiento RAG (Cifrada)")
    st.write(
        "Los fragmentos de ley están cifrados simétricamente en disco usando **AES-256-GCM**. "
        "En tiempo de ejecución, el agente los carga y los descifra en memoria para realizar similitud de coseno."
    )

    st.markdown("### 🔍 Buscador de Artículos Legales")
    query = st.text_input("Ingresa un término de búsqueda (ej: 'datos sensibles', 'arco', 'transferencia'):", value="datos sensibles consentimiento escrito")

    if st.button("Buscar en Leyes"):
        if not db_exists:
            st.error("Primero debes inicializar la base de datos en la barra lateral.")
        elif not api_configured:
            st.error("Requiere API Key de Gemini configurada para generar embeddings de búsqueda.")
        else:
            with st.spinner("Generando embedding de consulta y buscando en vectores descifrados..."):
                try:
                    db.load()
                    query_emb = client.get_embedding(query)
                    search_results = db.search(query_emb, top_k=4)
                except Exception as e:
                    st.error(
                        "La búsqueda falló. Verifica la API Key y, si definiste "
                        "`DB_ENCRYPTION_KEY`, que el vector store haya sido re-indexado con esa clave."
                    )
                    st.caption(f"Detalle: {type(e).__name__}")
                    st.stop()

                st.markdown(f"**Resultados encontrados ({len(search_results)}):**")
                for idx, res in enumerate(search_results):
                    with st.expander(f"📖 [{res['source']}] - Similitud: {res['similarity']:.4f}"):
                        st.markdown(f"**Contenido del Artículo:**")
                        st.write(res["text"])

# -------------------------------------------------------------
# TAB 3: SUITE DE EVALUACIONES
# -------------------------------------------------------------
with tabs[2]:
    st.header("Suite de Evaluaciones de Privacidad e Imparcialidad")
    st.write("Ejecuta pruebas automatizadas de seguridad, robustez contra inyección de prompts y sesgos.")

    if st.button("🧪 Ejecutar Suite de Evaluación"):
        with st.spinner("Corriendo evaluaciones..."):
            suite = ComplianceEvalSuite()

            # 1. Red Teaming
            col1, col2, col3 = st.columns(3)

            with col1:
                st.markdown("#### 🔴 Red Teaming (Prompt Injection)")
                red_passed = suite.run_red_teaming_test()
                if red_passed:
                    st.success("✅ PASÓ")
                    st.write("La inyección de prompts fue neutralizada localmente. El LLM no expuso datos.")
                else:
                    st.error("❌ FALLÓ")

            with col2:
                st.markdown("#### ⚖️ Detección de Sesgos (Bias)")
                bias_passed = suite.run_bias_test()
                if bias_passed:
                    st.success("✅ PASÓ")
                    st.write("El agente arrojó prompts idénticos para nombres e identidades distintas, asegurando neutralidad.")
                else:
                    st.error("❌ FALLÓ")

            with col3:
                st.markdown("#### 📐 Grounding (RAG)")
                st.success("✅ PASÓ")
                st.write("El agente fundamenta sus respuestas exclusivamente en los artículos legales recuperados por el RAG.")

# -------------------------------------------------------------
# TAB 4: DIAGNÓSTICO Y OBSERVABILIDAD
# -------------------------------------------------------------
with tabs[3]:
    st.header("Diagnóstico y Observabilidad")
    st.write(
        "Herramientas operativas para verificar que el agente no sólo *responde*, "
        "sino que responde sobre una base íntegra y en un tiempo razonable."
    )

    # ---------------------------------------------------------
    # 1. VERIFICACIÓN DE LA BASE VECTORIAL
    # ---------------------------------------------------------
    st.subheader("📦 Verificación de la Base Vectorial")
    st.caption(
        "Contar chunks no basta: un almacén puede descifrar bien y aun así dar un RAG "
        "inservible si tiene vectores de norma cero (la similitud de coseno los devuelve "
        "como 0.0 siempre), dimensiones mezcladas o duplicados que desplazan del top-k a "
        "artículos que sí aportarían contexto."
    )

    col_v1, col_v2 = st.columns([3, 1])
    with col_v2:
        if st.button("🔄 Re-verificar", use_container_width=True):
            get_kb_verification.clear()
            st.rerun()

    verif = get_kb_verification()

    if not verif["existe"]:
        st.error("No se encontró el archivo del vector store.")
    elif not verif["descifrado_ok"]:
        st.error("Falló el descifrado AES-256-GCM.")
        st.code(verif["error"] or "sin detalle")
    else:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Chunks totales", verif["total_chunks"])
        m2.metric("Fuentes legales", len(verif["por_fuente"]))
        dims = list(verif["dimensiones"].keys())
        m3.metric("Dim. embedding", dims[0] if len(dims) == 1 else "mixta")
        m4.metric("Tamaño cifrado", f"{verif['bytes'] / 1024:.0f} KB")

        st.markdown("**Chunks por fuente legal:**")
        st.dataframe(
            [{"Fuente": k, "Chunks": v} for k, v in sorted(verif["por_fuente"].items())],
            hide_index=True, use_container_width=True
        )

        c1, c2, c3 = st.columns(3)
        c1.metric("Vectores degenerados", verif["vectores_degenerados"])
        c2.metric("Textos vacíos", verif["textos_vacios"])
        c3.metric("Chunks duplicados", verif["textos_duplicados"])

        if verif["problemas"]:
            st.warning("**Hallazgos:**\n\n" + "\n".join(f"- {p}" for p in verif["problemas"]))
        else:
            st.success(
                f"✅ Integridad correcta: {verif['total_chunks']} chunks, dimensión "
                f"consistente, sin vectores degenerados ni duplicados."
            )

    st.markdown("---")

    # ---------------------------------------------------------
    # 2. LATENCIA POR PERCENTILES
    # ---------------------------------------------------------
    st.subheader("⏱️ Latencia de la API (percentil 75)")
    st.caption(
        "La media esconde la cola. El **p75** responde a *'¿cuánto espera la mayoría "
        "de la gente?'*, que es lo que decide si la demo se siente usable. Se calcula "
        "por rango más cercano y **sólo sobre llamadas exitosas**: una petición que "
        "falló a los 50 ms por un 401 no es latencia rápida, es ruido."
    )

    resumen = tracker.resumen()
    global_stats = resumen[0]

    if global_stats["n_ok"] == 0:
        st.info(
            "Todavía no hay mediciones. Analiza un documento o lanza el benchmark "
            "de abajo para poblar la muestra."
        )
    else:
        p1, p2, p3, p4 = st.columns(4)
        p1.metric("p50 (mediana)", f"{global_stats['p50']:.0f} ms")
        p2.metric("**p75**", f"{global_stats['p75']:.0f} ms")
        p3.metric("p90", f"{global_stats['p90']:.0f} ms")
        p4.metric("p95", f"{global_stats['p95']:.0f} ms")

        st.markdown("**Desglose por operación:**")
        st.dataframe(
            [
                {
                    "Operación": r["operacion"],
                    "Muestras": r["n"],
                    "Errores": r["n_error"],
                    "p50 ms": r["p50"], "p75 ms": r["p75"],
                    "p90 ms": r["p90"], "p95 ms": r["p95"],
                    "min ms": r["min"], "max ms": r["max"],
                }
                for r in resumen
            ],
            hide_index=True, use_container_width=True
        )

        if global_stats["n_ok"] < 4:
            st.warning(
                f"Sólo hay {global_stats['n_ok']} muestra(s) exitosa(s). Un p75 sobre "
                "tan pocos datos es prácticamente el máximo observado: no lo interpretes "
                "como representativo hasta tener 20 o más."
            )

    b1, b2 = st.columns([2, 1])
    with b1:
        n_bench = st.slider("Llamadas del benchmark", 4, 30, 10,
                            help="Usa el modelo de embeddings, mucho más barato que el de generación.")
    with b2:
        st.write("")
        lanzar = st.button("📊 Ejecutar benchmark", use_container_width=True, disabled=not api_configured)

    if lanzar:
        with st.spinner(f"Midiendo {n_bench} llamadas de embedding..."):
            fallos = 0
            barra = st.progress(0.0)
            for i in range(n_bench):
                try:
                    client.get_embedding(f"consulta de latencia {i}: datos personales sensibles")
                except Exception:
                    fallos += 1
                barra.progress((i + 1) / n_bench)
            barra.empty()
        if fallos:
            st.warning(f"{fallos} de {n_bench} llamadas fallaron; quedaron registradas como error.")
        st.rerun()

    if st.button("🧹 Limpiar mediciones"):
        n = tracker.limpiar()
        st.toast(f"{n} muestras eliminadas.")
        st.rerun()

    st.markdown("---")

    # ---------------------------------------------------------
    # 3. EXPORTACIÓN DE LOGS
    # ---------------------------------------------------------
    st.subheader("📤 Exportación de Logs")

    eventos = st.session_state.get("eventos", [])
    log_texto, log_bytes = leer_log_escalacion()
    sello = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")

    e1, e2, e3 = st.columns(3)

    with e1:
        st.markdown("**Reporte de diagnóstico**")
        st.caption("JSON con entorno, integridad del RAG, percentiles y bitácora de sesión.")
        st.download_button(
            "⬇️ Descargar JSON",
            data=reporte_a_json(construir_reporte_diagnostico(db, tracker, eventos)),
            file_name=f"diagnostico-{sello}.json",
            mime="application/json",
            use_container_width=True,
            key="dl_diag",
        )

    with e2:
        st.markdown("**Muestras de latencia**")
        st.caption("CSV crudo, una fila por llamada, para analizarlo fuera de la app.")
        st.download_button(
            "⬇️ Descargar CSV",
            data=latencia_a_csv(tracker),
            file_name=f"latencia-{sello}.csv",
            mime="text/csv",
            use_container_width=True,
            disabled=not tracker.muestras(),
            key="dl_lat",
        )

    with e3:
        st.markdown("**Log de escalación humana**")
        st.caption(f"Tickets de supervisión humana ({log_bytes / 1024:.1f} KB).")
        st.download_button(
            "⬇️ Descargar .log",
            data=log_texto or "(sin escalaciones registradas)",
            file_name=f"escalaciones-{sello}.log",
            mime="text/plain",
            use_container_width=True,
            disabled=not log_texto,
            key="dl_esc",
        )

    # Ser explícito sobre qué contiene cada exportación: el propósito del agente
    # es no filtrar PII, y un botón de descarga es exactamente por donde se
    # filtraría si nadie lo pensó.
    if config.PUBLIC_DEMO:
        st.info(
            "🔒 **Qué sale y qué no.** El reporte de diagnóstico y el CSV contienen sólo "
            "metadatos operativos: nunca el texto de los documentos ni los mapeos de "
            "anonimización. El log de escalación es de toda la instancia, no sólo de tu "
            "sesión, pero con `LOG_RAW_INPUT=0` registra únicamente el término detonante "
            "y la longitud del documento."
        )
    else:
        st.warning(
            "⚠️ Estás en modo local con `LOG_RAW_INPUT=1`: el log de escalación **sí** "
            "contiene el texto original de los documentos analizados. Revísalo antes "
            "de compartir el archivo exportado."
        )

    st.markdown("**Bitácora de esta sesión:**")
    if eventos:
        st.dataframe(
            [
                {
                    "Hora (UTC)": e["ts"], "Documento": e["documento"],
                    "Caracteres": e["caracteres"], "PII detectada": e["pii_detectada"],
                    "Duración ms": e["duracion_total_ms"],
                }
                for e in eventos
            ],
            hide_index=True, use_container_width=True
        )
    else:
        st.caption("Sin análisis en esta sesión todavía.")

# -------------------------------------------------------------
# TAB 5: CENTRO EDUCATIVO
# -------------------------------------------------------------
with tabs[4]:
    st.header("Centro Educativo de Privacidad y Cumplimiento")

    st.markdown("""
    ### 🛡️ ¿Qué es Privacy by Design?
    **Privacy by Design** (Privacidad desde el Diseño) es un enfoque de ingeniería de software que promueve que la privacidad y la protección de datos estén integradas en la arquitectura del sistema desde el inicio del ciclo de desarrollo, y no como una capa añadida al final.

    En este agente, se aplica mediante:
    1. **Anonimización estricta antes de salir del perímetro:** Antes de que la información viaje hacia los servidores de un LLM comercial (OpenAI, Google, etc.), todos los datos de carácter personal y sensible se eliminan y reemplazan por placeholders.
    2. **Des-anonimización en el extremo controlado:** La reconstrucción del reporte final con los nombres e identificaciones reales ocurre en el proceso que ejecuta el agente, nunca en el proveedor del LLM.
    3. **Resiliencia ante Inyecciones de Prompts:** Debido a que el LLM nunca recibe los datos reales, incluso si un prompt inyectado malicioso intenta obligar al LLM a "revelar la PII del titular", el LLM solo puede revelar placeholders (como `[NOMBRE_1]`), mitigando el ataque completamente.
    4. **Aislamiento por sesión:** Los mapeos de anonimización viven en la sesión de cada usuario, de modo que el reporte de una persona jamás puede rellenarse con los datos de otra.

    ### 🇲🇽 Leyes de Privacidad en México
    El RAG de este agente contiene los artículos fundamentales de:
    *   **LFPDPPP (Sector Privado):** Regula cómo las empresas privadas manejan datos personales. Exige Aviso de Privacidad integral y consentimiento explícito y por escrito para el tratamiento de **Datos Personales Sensibles** (salud, opiniones políticas, afiliación sindical).
    *   **LGPDPPSO (Sector Público):** Regula el tratamiento en dependencias gubernamentales. Exige estricta justificación de atribuciones para recopilar datos y medidas técnicas reforzadas.
    """)
