import os
import hashlib
from pathlib import Path
from dotenv import load_dotenv

# Directorio raíz del proyecto
BASE_DIR = Path(__file__).resolve().parent

# Cargar variables de entorno desde el .env de ESTA carpeta (en local).
# Se pasa la ruta explícita a propósito: load_dotenv() sin argumentos busca
# también en los directorios padre y acabaría heredando el .env del proyecto
# original, mezclando los secretos de las dos copias sin avisar.
# En Streamlit Community Cloud no existe .env: los secretos llegan por
# st.secrets y, si son de nivel raíz, también como variables de entorno.
load_dotenv(BASE_DIR / ".env")


def _secret(name: str, default: str | None = None) -> str | None:
    """
    Busca un valor primero en el entorno y, si no está, en st.secrets.

    En Streamlit Community Cloud los secretos de nivel raíz se exponen además
    como variables de entorno, así que os.getenv() basta en el caso normal.
    El fallback cubre el error de configuración más frecuente: haberlos anidado
    bajo una sección TOML (p. ej. `[gemini]`), donde ya NO se convierten en
    variables de entorno y os.getenv() devolvería None sin explicar por qué.

    Todo va dentro de un try: acceder a st.secrets sin un secrets.toml presente
    lanza excepción, y este módulo también lo importan scripts de CLI
    (populate_kb.py, run_agent.py) que corren fuera de Streamlit.
    """
    value = os.getenv(name)
    if value:
        return value

    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name])
        # Rescate: buscar la clave dentro de cualquier sección TOML.
        for section in st.secrets.values():
            if hasattr(section, "get") and section.get(name):
                return str(section[name])
    except Exception:
        pass

    return default


def _flag(name: str, default: str) -> bool:
    """Lee un interruptor booleano ('1', 'true', 'yes', 'on')."""
    return (_secret(name) or default).strip().lower() in ("1", "true", "yes", "on")


# -------------------------------------------------------------------------
# Detección del entorno de ejecución
# -------------------------------------------------------------------------
# Streamlit Community Cloud clona el repositorio en /mount/src/<repo> y ejecuta
# la app desde la raíz del repositorio. No publica una variable de entorno que
# identifique la plataforma, así que la presencia de ese directorio es la señal
# disponible más fiable.
IS_STREAMLIT_CLOUD = os.path.isdir("/mount/src")

# Hugging Face Spaces inyecta SPACE_ID. Se conserva la detección por si el
# proyecto vuelve a un Space, aunque hoy eso requiere plan de pago (ver DEPLOY.md).
IS_HF_SPACE = bool(os.getenv("SPACE_ID"))

IS_MANAGED_DEPLOY = IS_STREAMLIT_CLOUD or IS_HF_SPACE

# En un despliegue público el agente lo usan varias personas a la vez y de
# forma anónima. PUBLIC_DEMO endurece el comportamiento por defecto:
#   - No se escribe en el vector store compartido.
#   - No se persiste el texto crudo del usuario en los logs de escalación.
# Se puede forzar explícitamente añadiendo PUBLIC_DEMO = "1" a los secretos.
PUBLIC_DEMO = _flag("PUBLIC_DEMO", "1" if IS_MANAGED_DEPLOY else "0")

# Permitir que la app reescriba el vector store cifrado en disco.
ALLOW_KB_WRITES = _flag("ALLOW_KB_WRITES", "0" if PUBLIC_DEMO else "1")

# Permitir que el log de escalación humana guarde el texto original del usuario.
LOG_RAW_INPUT = _flag("LOG_RAW_INPUT", "0" if PUBLIC_DEMO else "1")

# Nombre legible del entorno, que la app muestra en la barra lateral para que
# una configuración incorrecta sea visible en vez de silenciosa.
if IS_STREAMLIT_CLOUD:
    ENV_NAME = "Streamlit Community Cloud"
elif IS_HF_SPACE:
    ENV_NAME = "Hugging Face Space"
else:
    ENV_NAME = "Local"

# -------------------------------------------------------------------------
# Configuración del LLM
# -------------------------------------------------------------------------
GEMINI_API_KEY = _secret("GEMINI_API_KEY")
GEMINI_MODEL = _secret("GEMINI_MODEL", "gemini-3.1-flash-lite")
EMBEDDING_MODEL = _secret("EMBEDDING_MODEL", "gemini-embedding-2")

# -------------------------------------------------------------------------
# Rutas de almacenamiento de datos
# -------------------------------------------------------------------------
# IMPORTANTE: todas las rutas se derivan de BASE_DIR (absoluta), nunca del
# directorio de trabajo. En Streamlit Community Cloud el working directory es
# siempre la RAÍZ DEL REPOSITORIO, no la carpeta de la app, así que cualquier
# ruta relativa apuntaría al lugar equivocado.
DATA_DIR = BASE_DIR / "data"
RAW_LAWS_DIR = DATA_DIR / "raw_laws"
TEST_DOCS_DIR = DATA_DIR / "test_documents"
KB_PATH = Path(os.getenv("KB_PATH", str(DATA_DIR / "vector_store.enc")))

# Directorio efímero y siempre escribible para artefactos de ejecución.
# El árbol del repositorio en la plataforma puede ser de solo lectura o
# reemplazarse en cada redeploy, así que los logs de escalación viven fuera.
RUNTIME_DIR = Path(os.getenv("RUNTIME_DIR", "/tmp/compliance_agent"))
ESCALATION_LOG_PATH = Path(
    os.getenv("ESCALATION_LOG_PATH", str(RUNTIME_DIR / "human_escalations.log"))
)

# -------------------------------------------------------------------------
# Clave de cifrado de la base vectorial
# -------------------------------------------------------------------------
# IMPORTANTE: el archivo data/vector_store.enc que se distribuye en este
# repositorio está cifrado con la clave educativa por defecto. Si defines
# DB_ENCRYPTION_KEY con otro valor, tendrás que re-indexar la base con
# `python populate_kb.py` o el descifrado fallará.
ENCRYPTION_KEY_RAW = _secret("DB_ENCRYPTION_KEY", "compliance_agent_educational_key_32bytes_!!")
ENCRYPTION_KEY = hashlib.sha256(ENCRYPTION_KEY_RAW.encode()).digest()

# Crear los directorios necesarios si no existen
os.makedirs(RAW_LAWS_DIR, exist_ok=True)
os.makedirs(TEST_DOCS_DIR, exist_ok=True)
os.makedirs(RUNTIME_DIR, exist_ok=True)
