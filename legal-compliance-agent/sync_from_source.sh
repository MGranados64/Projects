#!/usr/bin/env bash
#
# Re-copia desde el proyecto original (la carpeta padre) los módulos que NO
# tienen cambios específicos de despliegue. El proyecto original sigue siendo
# la fuente de verdad para la lógica del agente.
#
# Uso:  ./sync_from_source.sh            (copia)
#       ./sync_from_source.sh --check    (sólo reporta diferencias)
#
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$(dirname "$HERE")"

# Archivos que se copian tal cual desde el original.
SHARED=(
  anonymizer.py
  arco_tool.py
  compliance_agent.py
  gemini_client.py
  populate_kb.py
  run_agent.py
  walkthrough.md
  compliance_agent_evals_report.md
)

# Archivos con adaptaciones de despliegue: NUNCA se sobrescriben desde el
# original. Si cambias la lógica de alguno allá, hay que portar el cambio aquí
# a mano. Ver DEPLOY.md § "Qué se modificó".
ADAPTED=(
  app.py
  config.py
  knowledge_base.py
  logger_escalation.py
  eval_suite.py
  data/test_documents/prompt_injection_test.txt
)

if [ ! -f "$SRC/app.py" ]; then
  echo "ERROR: no se encontró el proyecto original en '$SRC'." >&2
  exit 1
fi

CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

echo "Origen : $SRC"
echo "Destino: $HERE"
echo

echo "── Archivos compartidos ──"
for f in "${SHARED[@]}"; do
  if [ ! -f "$SRC/$f" ]; then
    printf '  %-40s FALTA EN ORIGEN\n' "$f"
    continue
  fi
  if cmp -s "$SRC/$f" "$HERE/$f"; then
    printf '  %-40s sin cambios\n' "$f"
  elif [ "$CHECK_ONLY" = 1 ]; then
    printf '  %-40s DIFIERE\n' "$f"
  else
    cp "$SRC/$f" "$HERE/$f"
    printf '  %-40s actualizado\n' "$f"
  fi
done

echo
echo "── Datos (leyes y documentos de prueba, sin sobrescribir el fixture adaptado) ──"
for f in "$SRC"/data/raw_laws/*.txt; do
  [ -e "$f" ] || continue
  if [ "$CHECK_ONLY" = 0 ]; then
    cp "$f" "$HERE/data/raw_laws/"
  fi
  printf '  data/raw_laws/%s\n' "$(basename "$f")"
done
for f in "$SRC"/data/test_documents/*.txt; do
  [ -e "$f" ] || continue
  name="$(basename "$f")"
  if [ "$name" = "prompt_injection_test.txt" ]; then
    printf '  data/test_documents/%-25s OMITIDO (adaptado)\n' "$name"
    continue
  fi
  if [ "$CHECK_ONLY" = 0 ]; then
    cp "$f" "$HERE/data/test_documents/"
  fi
  printf '  data/test_documents/%s\n' "$name"
done

echo
echo "── Archivos adaptados (revisar a mano si el original cambió) ──"
for f in "${ADAPTED[@]}"; do
  printf '  %s\n' "$f"
done

echo
echo "Nota: .env y los logs de escalación NUNCA se copian."
