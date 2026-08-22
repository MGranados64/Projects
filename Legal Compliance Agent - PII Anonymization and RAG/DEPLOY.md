# Guía de despliegue

Esta carpeta (`deploy_hf/`) es una **copia adaptada** del proyecto original que
vive un nivel arriba. El original no fue modificado: sigue funcionando igual.

---

## 1. Qué se modificó respecto al original

Cinco archivos tienen cambios específicos de despliegue. Todos los demás son
copias byte a byte y se pueden refrescar con `./sync_from_source.sh`.

### `app.py` — aislamiento por sesión (el cambio importante)

El original hacía:

```python
@st.cache_resource
def get_clients():
    client = GeminiClient()
    db = EncryptedVectorStore()
    agent = ComplianceAgent(client, db)   # ← incluye el PIIAnonymizer
    return client, db, agent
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

Otros cambios menores en `app.py`:

- El escudo del sidebar era una imagen remota de `img.icons8.com`; ahora es un
  emoji, para que la app no dependa de un host externo.
- El mensaje de "falta API Key" distingue si corre en un Space o en local.
- Las excepciones de la API se capturan: la traza cruda de Streamlit puede
  mostrar la URL de Gemini, que lleva la API key en el query string.
- Banner de demo pública y ruta del log de escalación tomada de `config`.

### `config.py`

Detecta el entorno (`SPACE_ID` lo inyecta Hugging Face), expone los modelos y
rutas como variables de entorno, y añade tres interruptores: `PUBLIC_DEMO`,
`ALLOW_KB_WRITES` y `LOG_RAW_INPUT`.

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
con un CURP y un domicilio inventados. Como esto se publica en GitHub y en un
Space público, se sustituyó por una identidad claramente ficticia
(*Ricardo Montesinos Vega*). Las aserciones de `eval_suite.py` se actualizaron
en consecuencia; la prueba es estructuralmente idéntica y sigue pasando.

---

## 2. GitHub → Hugging Face Spaces

### 2.1 Antes de empezar: rota tu API key

El `.env` del proyecto original contiene una `GEMINI_API_KEY` real. **No se
copió** a esta carpeta y está en `.gitignore`. Aun así, si en algún momento esa
clave llegó a un repositorio, revócala en Google AI Studio y genera una nueva:
el historial de git conserva los archivos borrados.

### 2.2 Ubicación en el repositorio de GitHub

Esta app vive dentro del monorepo
[MGranados64/IA-Projects](https://github.com/MGranados64/IA-Projects), en la
carpeta:

```
Legal Compliance Agent - PII Anonymization and RAG/
```

Como Hugging Face espera el `README.md` con front-matter en la **raíz del
Space**, y aquí la app está en una subcarpeta, el workflow publica sólo el
contenido de esa carpeta mediante la variable `SPACE_SUBDIR`. Por eso
`sync-to-hf-space.yml` vive en `.github/workflows/` de la **raíz del repo**:
GitHub Actions no detecta workflows dentro de subcarpetas.

El job está condicionado a `vars.HF_OWNER != '' && vars.HF_SPACE != ''`, así
que mientras no configures la sincronización (§2.5) no se ejecuta, y los push
de otros proyectos del monorepo no quedan marcados en rojo.

### 2.3 Crear el Space

En [huggingface.co/new-space](https://huggingface.co/new-space):

- **SDK**: Streamlit
- **Hardware**: CPU basic (gratis)
- **Visibilidad**: Public o Private, a tu criterio

### 2.4 Configurar el secreto en el Space

**Settings → Variables and secrets → New secret**

| Nombre | Valor |
|---|---|
| `GEMINI_API_KEY` | tu clave |

Debe ser un **Secret**, no una *Variable*: las Variables son visibles
públicamente en la página del Space.

### 2.5 Conectar la sincronización automática

1. **Token de HF**: [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens)
   → nuevo token *fine-grained* con permiso de **escritura sobre ese Space**.
2. En GitHub → **Settings → Secrets and variables → Actions**:

   | Pestaña | Nombre | Valor |
   |---|---|---|
   | Secrets | `HF_TOKEN` | el token |
   | Variables | `HF_OWNER` | tu usuario/org de HF |
   | Variables | `HF_SPACE` | el nombre del Space |
   | Variables | `SPACE_SUBDIR` | sólo si la app está en subcarpeta |

3. Haz push a `main` (o lanza el workflow a mano desde la pestaña *Actions*).

El workflow construye un árbol limpio, verifica que no se cuele ningún `.env` o
`.log`, y hace `push --force` al Space. El Space queda como espejo: **su
historial se reescribe en cada sincronización**, así que no edites archivos
directamente en Hugging Face — se perderán en el siguiente push.

### 2.6 Verificar

Abre los *Logs* del Space. Señales de que todo está bien:

- El sidebar muestra 🟢 en API Key y en Vector Store.
- La pestaña *Base RAG Cifrada* devuelve artículos con su similitud.
- Analizar `contrato_servicio_falso.txt` produce el reporte y dispara la alerta
  de escalación humana.

---

## 3. ¿Se puede en una cuenta gratuita de AWS o Azure?

Respuesta corta: **sí, pero ninguna de las dos ofrece hoy un "gratis
permanente" cómodo para esta app**, y ambas exigen tarjeta de crédito sin tope
de gasto por defecto. Para un proyecto de curso, Hugging Face Spaces es
estrictamente mejor: gratis indefinido, sin tarjeta, y estructuralmente
incapaz de generarte una factura.

El obstáculo técnico común es que **Streamlit necesita un WebSocket persistente**
y un proceso siempre vivo. Eso descarta de entrada las opciones serverless más
baratas (AWS Lambda, Azure Functions, Azure Static Web Apps).

### AWS

| Opción | Viabilidad | Costo real |
|---|---|---|
| **EC2 `t3.micro`** + nginx | ✅ Funciona bien | Depende de cuándo abriste la cuenta (ver abajo) |
| **Lambda** | ❌ No sirve | Sin proceso persistente ni WebSocket |
| **App Runner / ECS Fargate** | ✅ Técnicamente | Sin capa gratuita: se paga desde el primer día |
| **Lightsail** | ✅ Funciona | Meses gratis de promoción, luego ~$5–7/mes |

El punto crítico es la fecha de tu cuenta:

- **Cuentas anteriores al 15 de julio de 2025** conservan la capa gratuita
  clásica: 750 h/mes de `t2.micro`/`t3.micro` durante **12 meses**. Con eso, un
  EC2 con el `Dockerfile` incluido corre gratis un año.
- **Cuentas nuevas** ya no tienen esas 750 h. AWS pasó a un modelo de créditos:
  hasta **$200 en créditos con validez de 6 meses** ($100 al registrarte y hasta
  $100 más por usar servicios). Un `t3.micro` encendido todo el mes **consume**
  de ese crédito; cuando se agota, empieza a facturarse a tarifa normal
  (~$8–10/mes).

Es decir: en una cuenta nueva, AWS no es "gratis", es "prepagado por 6 meses".

### Azure

| Opción | Viabilidad | Costo real |
|---|---|---|
| **App Service F1** (el tier "gratis") | ❌ **No sirve** | — |
| **Container Apps** (Consumption) | ✅ Mejor opción | Gratis si escala a cero; ~$10–15/mes si siempre activo |
| **App Service B1** | ✅ Funciona | ~$13/mes, o gratis con el crédito inicial |
| **VM B1s** | ✅ Funciona | 750 h/mes gratis los primeros 12 meses |

**El F1 gratuito no sirve y conviene saberlo antes de invertir tiempo:** no
soporta WebSockets (Streamlit no puede funcionar), está limitado a 60 minutos de
CPU al día, no permite *Always On* y la app se duerme a los 20 minutos de
inactividad. Para Streamlit en App Service hace falta **B1 o superior** con
WebSockets habilitado explícitamente:

```bash
az webapp config set --name MI-APP --resource-group MI-RG --web-sockets-enabled true
```

**Azure Container Apps es la ruta gratuita real.** Cada suscripción recibe un
descuento mensual de **180,000 vCPU-segundos, 360,000 GiB-segundos y 2 millones
de peticiones HTTP**. La aritmética decide si pagas o no:

- Con **`min-replicas 0`** (escala a cero cuando nadie la usa), una demo de bajo
  tráfico cabe holgadamente dentro del descuento → **$0**. El costo es el
  arranque en frío de ~10–30 s en la primera visita.
- Con **`min-replicas 1`** (siempre encendida), una réplica de 0.25 vCPU consume
  0.25 × 2,592,000 = **648,000 vCPU-segundos al mes**, unas 3.6× el descuento
  gratuito. Te facturarán el excedente.

Para esta app, escalar a cero es aceptable: es una demo educativa, no un
servicio con SLA. Despliegue aproximado:

```bash
az containerapp up \
  --name compliance-agent \
  --resource-group mi-rg \
  --location eastus \
  --source . \
  --ingress external --target-port 8000 \
  --env-vars PUBLIC_DEMO=1

az containerapp secret set \
  --name compliance-agent --resource-group mi-rg \
  --secrets gemini-key=TU_API_KEY

az containerapp update \
  --name compliance-agent --resource-group mi-rg \
  --min-replicas 0 --max-replicas 1 \
  --set-env-vars GEMINI_API_KEY=secretref:gemini-key
```

Usa el perfil de carga de trabajo **Consumption** (el de por defecto): los
perfiles dedicados tienen costo base aunque no haya tráfico.

### Recomendación

1. **Hugging Face Spaces** para el entregable. Es el caso de uso exacto.
2. Si el objetivo del módulo es *demostrar despliegue en nube*, **Azure
   Container Apps con `min-replicas 0`** es la opción con mejor relación
   esfuerzo/costo, y el `Dockerfile` de esta carpeta ya sirve tal cual.
3. En AWS, **EC2 `t3.micro`** sólo si tu cuenta es anterior a julio de 2025.

En AWS y Azure, antes de desplegar: configura un **presupuesto con alertas**
(AWS Budgets / Azure Cost Management). Ninguna de las dos corta el gasto
automáticamente al agotarse los créditos.

> Las condiciones de las capas gratuitas cambian con frecuencia. Los datos de
> arriba son de agosto de 2026; confírmalos en la página de precios oficial
> antes de comprometerte.

**Fuentes:**
[AWS Free Tier: $200 en créditos y plan gratuito de 6 meses](https://aws.amazon.com/about-aws/whats-new/2025/07/aws-free-tier-credits-month-free-plan/) ·
[Azure App Service — planes de hospedaje](https://learn.microsoft.com/en-us/azure/app-service/overview-hosting-plans) ·
[Facturación en Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/billing) ·
[Desplegar Streamlit en Azure Web App](https://techcommunity.microsoft.com/blog/appsonazureblog/deploy-streamlit-on-azure-web-app/4276108)

---

## 4. Mantener sincronizado con el original

```bash
./sync_from_source.sh --check   # ver qué difiere
./sync_from_source.sh           # copiar los módulos compartidos
```

El script nunca sobrescribe los cinco archivos adaptados de la sección 1, y
nunca copia `.env` ni los logs de escalación.
