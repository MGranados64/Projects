# 🛡️ Agente de Cumplimiento Legal y de Privacidad

<p align="center">
  <a href="https://legal-compliance-agent.streamlit.app/" target="_blank">
    <img src="https://img.shields.io/badge/Ver%20demo%20en%20vivo-Streamlit-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white" alt="Demo en vivo">
  </a>
</p>

**▶️ App desplegada: <https://legal-compliance-agent.streamlit.app/>**

> La app hiberna tras 12 horas sin tráfico. Si ves una pantalla de reposo, pulsa
> el botón para reactivarla; tarda unos 30 segundos en arrancar.

Agente educativo que analiza contratos y avisos de privacidad frente a la
**LFPDPPP** (sector privado) y la **LGPDPPSO** (sector público) de México,
aplicando **Privacy by Design**: la PII se enmascara *antes* de que el texto
salga hacia el LLM comercial.

> ⚠️ **Demo educativa.** No introduzcas datos personales reales. Esta
> herramienta no constituye asesoría legal.

## Cómo funciona

| Paso | Qué ocurre | Dónde |
|---|---|---|
| 1. Percepción | Detección heurística de nombres, CURP, RFC, teléfonos, correos y domicilios | En el servidor de la app |
| 2. Anonimización | Sustitución por placeholders `[NOMBRE_1]`, `[CURP_1]`… | En el servidor de la app |
| 3. RAG | Similitud de coseno contra un vector store **cifrado con AES-256-GCM** | En el servidor de la app |
| 4. Respuesta | Gemini genera el reporte de riesgos, viendo **sólo** placeholders | API de Google |
| 5. Des-anonimización | Los placeholders se restauran para lectura humana | En el servidor de la app |

Como el LLM nunca recibe los datos reales, una inyección de prompts que exija
"revela la PII del titular" sólo puede devolver `[NOMBRE_1]`.

Los mapeos de anonimización viven en `st.session_state`, aislados por sesión de
navegador, de modo que el reporte de una persona nunca se rellena con los datos
de otra.

## Configuración

La app necesita un secreto: `GEMINI_API_KEY`.

**En Streamlit Community Cloud** — *Manage app → Settings → Secrets*, en TOML y
**al nivel raíz**, sin sección `[...]`:

```toml
GEMINI_API_KEY = "tu-clave"
```

Sólo los secretos de nivel raíz se exponen también como variables de entorno,
que es como los lee `config.py`.

**En local** — copia `.env.example` a `.env`, o
`.streamlit/secrets.toml.example` a `.streamlit/secrets.toml`.

### Variables opcionales

| Variable | Default | Para qué sirve |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Modelo de generación |
| `EMBEDDING_MODEL` | `gemini-embedding-2` | Modelo de embeddings |
| `PUBLIC_DEMO` | auto | Endurece el modo multi-usuario |
| `ALLOW_KB_WRITES` | `0` si `PUBLIC_DEMO` | Permite reescribir el vector store |
| `LOG_RAW_INPUT` | `0` si `PUBLIC_DEMO` | Persiste el texto crudo en los logs |
| `DB_ENCRYPTION_KEY` | clave educativa | ⚠️ Si la cambias, hay que re-indexar |

`PUBLIC_DEMO` se activa solo cuando la app detecta que corre en una plataforma
gestionada. La barra lateral muestra siempre el entorno y el modo activo.

La base vectorial cifrada (`data/vector_store.enc`) viene pre-construida, así
que la app arranca sin necesidad de re-indexar.

## Ejecutar en local

```bash
pip install -r requirements.txt
cp .env.example .env      # y escribe tu GEMINI_API_KEY
streamlit run app.py
```

Para correr las pruebas:

```bash
pip install -r requirements-dev.txt && pytest tests/ -q
```

## Despliegue

El flujo hacia Streamlit Community Cloud, y las alternativas en AWS y Azure,
están en [DEPLOY.md](DEPLOY.md).
