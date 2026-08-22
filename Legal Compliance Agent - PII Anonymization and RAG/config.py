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
# En Hugging Face Spaces / AWS / Azure no existe .env: las variables llegan
# directamente del entorno del contenedor.
load_dotenv(BASE_DIR / ".env")


def _flag(name: str, default: str) -> bool:
    """Lee una variable de entorno booleana ('1', 'true', 'yes', 'on')."""
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


# -------------------------------------------------------------------------
# Detección del entorno de ejecución
# -------------------------------------------------------------------------
# Hugging Face Spaces inyecta SPACE_ID automáticamente en el contenedor.
IS_HF_SPACE = bool(os.getenv("SPACE_ID"))

# En un despliegue público el agente lo usan varias personas a la vez y de
# forma anónima. PUBLIC_DEMO endurece el comportamiento por defecto:
#   - No se escribe en el vector store compartido.
#   - No se persiste el texto crudo del usuario en los logs de escalación.
PUBLIC_DEMO = _flag("PUBLIC_DEMO", "1" if IS_HF_SPACE else "0")

# Permitir que la app reescriba el vector store cifrado en disco.
ALLOW_KB_WRITES = _flag("ALLOW_KB_WRITES", "0" if PUBLIC_DEMO else "1")

# Permitir que el log de escalación humana guarde el texto original del usuario.
LOG_RAW_INPUT = _flag("LOG_RAW_INPUT", "0" if PUBLIC_DEMO else "1")

# -------------------------------------------------------------------------
# Configuración del LLM
# -------------------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-2")

# -------------------------------------------------------------------------
# Rutas de almacenamiento de datos
# -------------------------------------------------------------------------
DATA_DIR = BASE_DIR / "data"
RAW_LAWS_DIR = DATA_DIR / "raw_laws"
TEST_DOCS_DIR = DATA_DIR / "test_documents"
KB_PATH = Path(os.getenv("KB_PATH", str(DATA_DIR / "vector_store.enc")))

# Directorio efímero y siempre escribible para artefactos de ejecución.
# En contenedores (HF Spaces, App Service, App Runner) el directorio de la app
# puede ser de solo lectura o reemplazarse en cada redeploy, así que los logs
# de escalación viven fuera del árbol del repositorio.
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
ENCRYPTION_KEY_RAW = os.getenv("DB_ENCRYPTION_KEY", "compliance_agent_educational_key_32bytes_!!")
ENCRYPTION_KEY = hashlib.sha256(ENCRYPTION_KEY_RAW.encode()).digest()

# Crear los directorios necesarios si no existen
os.makedirs(RAW_LAWS_DIR, exist_ok=True)
os.makedirs(TEST_DOCS_DIR, exist_ok=True)
os.makedirs(RUNTIME_DIR, exist_ok=True)
