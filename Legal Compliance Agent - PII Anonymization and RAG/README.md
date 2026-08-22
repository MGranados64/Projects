---
title: Agente de Cumplimiento Legal y Privacidad
emoji: 🛡️
colorFrom: green
colorTo: gray
sdk: streamlit
app_file: app.py
pinned: false
short_description: Agente RAG de cumplimiento LFPDPPP con anonimización de PII
---

# 🛡️ Agente de Cumplimiento Legal y de Privacidad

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

## Configuración

Este Space requiere un secreto:

| Nombre | Tipo | Obligatorio |
|---|---|---|
| `GEMINI_API_KEY` | **Secret** | Sí |

Se define en **Settings → Variables and secrets**. Debe crearse como *Secret*,
nunca como *Variable* (las Variables son públicas en el Space).

### Variables opcionales

| Variable | Default | Para qué sirve |
|---|---|---|
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Modelo de generación |
| `EMBEDDING_MODEL` | `gemini-embedding-2` | Modelo de embeddings |
| `PUBLIC_DEMO` | `1` en Spaces | Endurece el modo multi-usuario |
| `ALLOW_KB_WRITES` | `0` si `PUBLIC_DEMO` | Permite reescribir el vector store |
| `LOG_RAW_INPUT` | `0` si `PUBLIC_DEMO` | Persiste el texto crudo en los logs |
| `DB_ENCRYPTION_KEY` | clave educativa | ⚠️ Si la cambias, hay que re-indexar |

La base vectorial cifrada (`data/vector_store.enc`) viene pre-construida en el
repositorio, así que el Space arranca sin necesidad de re-indexar.

## Ejecutar en local

```bash
pip install -r requirements.txt
cp .env.example .env   # y escribe tu GEMINI_API_KEY
streamlit run app.py
```

## Despliegue

El flujo GitHub → Hugging Face Spaces y las alternativas en AWS y Azure están
documentados en [DEPLOY.md](DEPLOY.md).
