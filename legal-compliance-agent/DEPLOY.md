# Guía de despliegue

Esta carpeta es una **copia adaptada** del proyecto original que vive un nivel
arriba. El original no fue modificado: sigue funcionando igual.

**Destino de despliegue: Streamlit Community Cloud.** La sección 2 explica por
qué no Hugging Face Spaces.

---

## 1. Qué se modificó respecto al original

Cinco archivos tienen cambios específicos de despliegue. Todos los demás son
copias byte a byte y se pueden refrescar con `./sync_from_source.sh`.

### `app.py` — aislamiento por sesión (el cambio importante)

El original hacía:

```python
@st.cache_resource
def get_clients():
    agent = ComplianceAgent(client, db)   # ← incluye el PIIAnonymizer
```

`@st.cache_resource` devuelve **un único objeto compartido por todas las
sesiones del servidor**. En local, con un solo usuario, es correcto. Desplegado
es una fuga de PII entre usuarios:

1. Ana analiza su contrato → el anonimizador guarda `{'[NOMBRE_1]': 'Ana Ruiz'}`.
2. Beto analiza el suyo en otra pestaña → el **mismo** anonimizador ahora tiene
   los mapeos de ambos.
3. `deanonymize()` recorre *todo* el diccionario de mapeos y reemplaza cada
   placeholder que encuentre. El reporte de Beto también contiene `[NOMBRE_1]`,
   así que se rellena con **"Ana Ruiz"**.

Es precisamente el fallo que este agente existe para demostrar que se evita, y
sólo aparece al desplegarlo. La versión adaptada cachea globalmente sólo el
`GeminiClient` (que no guarda estado de usuario) y crea el agente, su
anonimizador y su vista del vector store dentro de `st.session_state`, que
Streamlit aísla por sesión de navegador.

Otros cambios en `app.py`:

- La barra lateral muestra el **entorno detectado y el modo de privacidad
  activo**. Una configuración incorrecta en la nube sería invisible de otro
  modo, y determina si se persiste PII.
- El escudo del sidebar era una imagen remota de `img.icons8.com`; ahora es un
  emoji, para no depender de un host externo.
- Las excepciones de la API se capturan: la traza cruda de Streamlit puede
  mostrar la URL de Gemini, que lleva la API key en el query string.
- Banner de demo pública y ruta del log de escalación tomada de `config`.
- Se eliminó `import numpy as np`, que no se usaba.

### `config.py`

- Detecta el entorno: `/mount/src` (Streamlit Cloud) o `SPACE_ID` (HF Spaces).
- Lee secretos con `os.getenv` y, como rescate, desde `st.secrets`.
- Expone modelos y rutas como variables configurables.
- Añade tres interruptores: `PUBLIC_DEMO`, `ALLOW_KB_WRITES`, `LOG_RAW_INPUT`.
- **Todas las rutas derivan de `BASE_DIR` (absoluta), nunca del directorio de
  trabajo.** Esto es lo que hace que la app funcione desde una subcarpeta (§3.2).

### `knowledge_base.py`

`save()` respeta `ALLOW_KB_WRITES`. El vector store es un recurso compartido: el
botón de purgado ARCO llamaba a `delete_user_data()` → `save()`, así que
cualquier visitante podía borrar artículos de ley del archivo cifrado **para
todos los demás**. Con `ALLOW_KB_WRITES=0` el borrado sigue siendo visible en la
sesión, pero el disco queda intacto.

### `logger_escalation.py`

- El log va a `config.RUNTIME_DIR` (`/tmp`, siempre escribible) en vez de una
  ruta relativa dentro del repositorio.
- Con `LOG_RAW_INPUT=0` registra sólo metadatos (término detonante y longitud)
  en lugar del texto original. El original escribía
  `f"El usuario ingresó: '{user_input}'"` — es decir, volcaba a disco el
  documento con PII que el agente acababa de anonimizar.

### `data/test_documents/prompt_injection_test.txt` y `eval_suite.py`

El fixture adversarial usaba el nombre de una persona real y verificable junto
con un CURP y un domicilio inventados. Como esto se publica en un repositorio
público, se sustituyó por una identidad claramente ficticia
(*Ricardo Montesinos Vega*). Las aserciones de `eval_suite.py` se actualizaron
en consecuencia; la prueba es estructuralmente idéntica y sigue pasando.

---

## 2. Por qué no Hugging Face Spaces

Hugging Face cerró la puerta a este caso de uso. De su documentación oficial:

> "Static Spaces are free for everyone. Gradio and Docker Spaces run on compute
> and require a paid plan to create: PRO for personal accounts, Team or
> Enterprise for organizations."

Y en la misma página, sobre la creación de un Space:

> "The Hub offers three SDK options: Gradio, Docker and static HTML."

Dos consecuencias:

1. **Streamlit ya no figura como SDK.** Un `sdk: streamlit` en el front-matter
   del README no es una opción válida al crear un Space nuevo.
2. La única vía restante sería empaquetar la app como **Docker Space**, y eso
   **requiere plan PRO** ($9/mes para cuentas personales). Los Static Spaces,
   los únicos gratuitos, no ejecutan Python.

El hardware **CPU Basic sigue siendo gratuito** (2 vCPU, 16 GB) — la restricción
no es de hardware sino de *creación* de Spaces con cómputo. Por eso el
`Dockerfile` de esta carpeta se conserva: sigue siendo válido si algún día hay
plan PRO, y sirve tal cual para AWS y Azure (§4).

---

## 3. Streamlit Community Cloud

### 3.1 Qué exige la plataforma

| Requisito | Estado en este proyecto |
|---|---|
| Repositorio de GitHub público | ✅ [IA-Projects](https://github.com/MGranados64/IA-Projects) |
| `requirements.txt` en la raíz del repo **o** junto al entrypoint | ✅ junto a `app.py` (tiene precedencia) |
| Un solo archivo de dependencias | ✅ sólo `requirements.txt` es reconocido |
| `.streamlit/config.toml` en la **raíz del repositorio** | ⚠️ ver §3.2 |
| Python | 3.12 por defecto, igual que el entorno local |
| Sin soporte de Dockerfile | el `Dockerfile` se ignora, no estorba |

Sobre el archivo de dependencias: Community Cloud busca en orden `uv.lock`,
`Pipfile`, `environment.yml`, `requirements.txt`, `pyproject.toml`, y usa **sólo
el primero que encuentra**. Aquí no hay ambigüedad: `requirements-dev.txt` y
`requirements-lock.txt` no están en esa lista y se ignoran, que es justo lo que
queremos — `pytest` no debe instalarse en producción.

### 3.2 Las dos trampas de desplegar desde una subcarpeta

**El working directory es la raíz del repositorio**, no la carpeta de la app.
La documentación es explícita: *"On Community Cloud, the working directory is
always the root of your repository."*

1. **Imports.** Sin intervención, `import config` fallaría con
   `ModuleNotFoundError`. Lo resuelve la línea que `app.py` ya tenía:
   `sys.path.append(os.path.dirname(os.path.abspath(__file__)))`.
2. **Rutas de datos.** Cualquier ruta relativa apuntaría a la raíz del repo.
   Por eso `config.py` deriva todo de `BASE_DIR = Path(__file__).resolve().parent`.

**`.streamlit/config.toml` debe estar en la raíz del repositorio**, aunque el
entrypoint esté en una subcarpeta. La documentación lo dice literalmente:
*"when your entrypoint file is in a subdirectory, the configuration file must
stay at the root."*

Por eso el archivo existe **duplicado**: la copia en esta carpeta sirve para el
desarrollo local (cuando ejecutas `streamlit run` desde aquí) y la de la raíz
del repositorio es la que lee la nube. Si cambias los colores, cambia las dos.

Sin ese tema, los widgets de Streamlit se renderizan en tema claro sobre el
fondo oscuro que impone el CSS de `app.py`.

### 3.3 Nombre de la carpeta

La carpeta en el repositorio se llama `legal-compliance-agent`, sin espacios,
a diferencia del resto de proyectos de IA-Projects. El *main file path* del
formulario de despliegue es una ruta que la plataforma procesa internamente, y
un nombre con espacios es un riesgo innecesario de fallo difícil de diagnosticar.
Los demás proyectos del monorepo son archivos de código que nadie ejecuta desde
un formulario, así que ahí la convención con espacios no molesta.

### 3.4 Desplegar

1. Entra a [share.streamlit.io](https://share.streamlit.io) e inicia sesión con
   GitHub. Autoriza el acceso al repositorio.
2. **Create app → Deploy a public app from GitHub**, y rellena:

   | Campo | Valor |
   |---|---|
   | Repository | `MGranados64/IA-Projects` |
   | Branch | `main` |
   | Main file path | `legal-compliance-agent/app.py` |
   | App URL | el subdominio que prefieras |

3. En **Advanced settings**: Python `3.12`, y pega en **Secrets**:

   ```toml
   GEMINI_API_KEY = "tu-clave"
   ```

   Al nivel raíz, sin sección `[...]`. Es el error de configuración más común:
   anidados bajo `[gemini]` dejan de exponerse como variables de entorno.

4. **Deploy**. El primer build tarda unos minutos instalando dependencias.

Cada push a `main` que toque la carpeta redespliega automáticamente. No hace
falta ningún workflow de GitHub Actions — por eso se eliminó el que sincronizaba
con Hugging Face.

### 3.5 Límites del plan gratuito

| Límite | Valor | Impacto aquí |
|---|---|---|
| Memoria | ~690 MB – 2.7 GB | Suficiente: el vector store descifrado ocupa ~1.5 MB por sesión |
| Hibernación | tras 12 h sin tráfico | Quien abra el enlace verá una pantalla de "wake up" y un botón |
| Apps públicas | ilimitadas | — |
| Apps privadas | 1 | — |
| Dominio propio | no disponible | — |

La hibernación es lo único que conviene avisar si vas a compartir el enlace para
evaluación: la primera visita tras un día de inactividad requiere un clic extra
y ~30 segundos de arranque.

Si la app se pasa de memoria verás *"🤯 This app has gone over its resource
limits"*. Desde **Manage app** puedes reiniciarla para limpiar memoria.

### 3.6 Verificar

- La barra lateral debe decir `Entorno: Streamlit Community Cloud` y
  `Modo: 🔒 Demo pública (endurecido)`. Si dice `Local`, la detección falló:
  añade `PUBLIC_DEMO = "1"` a los secretos.
- 🟢 en API Key y en Vector Store.
- La pestaña *Base RAG Cifrada* devuelve artículos con su similitud.
- Analizar `contrato_servicio_falso.txt` produce el reporte y dispara la alerta
  de escalación humana.

---

## 4. ¿Se puede en una cuenta gratuita de AWS o Azure?

Respuesta corta: **sí, pero ninguna de las dos ofrece hoy un "gratis
permanente"**, y ambas exigen tarjeta de crédito sin tope de gasto por defecto.
Para un proyecto de curso, Streamlit Community Cloud es mejor: gratis
indefinido, sin tarjeta, y estructuralmente incapaz de generarte una factura.

El obstáculo técnico común es que **Streamlit necesita un WebSocket persistente**
y un proceso siempre vivo. Eso descarta las opciones serverless más baratas
(AWS Lambda, Azure Functions, Azure Static Web Apps).

### AWS

| Opción | Viabilidad | Costo real |
|---|---|---|
| **EC2 `t3.micro`** + nginx | ✅ Funciona bien | Depende de cuándo abriste la cuenta |
| **Lambda** | ❌ No sirve | Sin proceso persistente ni WebSocket |
| **App Runner / ECS Fargate** | ✅ Técnicamente | Sin capa gratuita |
| **Lightsail** | ✅ Funciona | Meses gratis de promoción, luego ~$5–7/mes |

El punto crítico es la fecha de tu cuenta:

- **Cuentas anteriores al 15 de julio de 2025** conservan la capa gratuita
  clásica: 750 h/mes de `t2.micro`/`t3.micro` durante **12 meses**.
- **Cuentas nuevas** ya no tienen esas 750 h. AWS pasó a créditos: hasta **$200
  con validez de 6 meses**. Un `t3.micro` encendido todo el mes **consume** de
  ese crédito; al agotarse se factura a tarifa normal (~$8–10/mes).

### Azure

| Opción | Viabilidad | Costo real |
|---|---|---|
| **App Service F1** (el tier "gratis") | ❌ **No sirve** | — |
| **Container Apps** (Consumption) | ✅ Mejor opción | Gratis si escala a cero |
| **App Service B1** | ✅ Funciona | ~$13/mes |
| **VM B1s** | ✅ Funciona | 750 h/mes gratis los primeros 12 meses |

**El F1 gratuito no sirve:** no soporta WebSockets, está limitado a 60 minutos
de CPU al día y la app se duerme a los 20 minutos. Para Streamlit en App Service
hace falta **B1 o superior** con WebSockets habilitado:

```bash
az webapp config set --name MI-APP --resource-group MI-RG --web-sockets-enabled true
```

**Azure Container Apps es la ruta gratuita real.** Cada suscripción recibe un
descuento mensual de **180,000 vCPU-segundos, 360,000 GiB-segundos y 2 millones
de peticiones**. La aritmética decide:

- Con **`min-replicas 0`**, una demo de bajo tráfico cabe dentro del descuento →
  **$0**, a cambio de ~10–30 s de arranque en frío en la primera visita.
- Con **`min-replicas 1`**, una réplica de 0.25 vCPU consume
  0.25 × 2,592,000 = **648,000 vCPU-segundos/mes**, unas 3.6× el descuento.

El `Dockerfile` de esta carpeta sirve tal cual:

```bash
az containerapp up --name compliance-agent --resource-group mi-rg \
  --source . --ingress external --target-port 8000 \
  --env-vars PUBLIC_DEMO=1
```

Usa el perfil **Consumption** (el de por defecto): los dedicados tienen costo
base aunque no haya tráfico. Y configura un **presupuesto con alertas** — ni AWS
ni Azure cortan el gasto automáticamente al agotarse los créditos.

> Las condiciones de las capas gratuitas cambian con frecuencia. Los datos son
> de agosto de 2026; confírmalos antes de comprometerte.

**Fuentes:**
[Spaces Overview (HF)](https://huggingface.co/docs/hub/spaces-overview) ·
[Streamlit — file organization](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/file-organization) ·
[Streamlit — app dependencies](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/app-dependencies) ·
[Streamlit — secrets management](https://docs.streamlit.io/develop/concepts/connections/secrets-management) ·
[AWS Free Tier: créditos y plan de 6 meses](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan/) ·
[Facturación en Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/billing)

---

## 5. Mantener sincronizado con el original

```bash
./sync_from_source.sh --check   # ver qué difiere
./sync_from_source.sh           # copiar los módulos compartidos
```

El script nunca sobrescribe los cinco archivos adaptados de la sección 1, y
nunca copia `.env` ni los logs de escalación.
