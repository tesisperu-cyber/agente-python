# agent-forge — un agente que crea agentes

Casi todos los tutoriales enseñan a **una persona** a escribir un agente a mano. Este proyecto prueba otra idea:
darle a un agente el **método** para diseñar, comprobar y corregir otros agentes, con una persona que da el visto bueno final.

> Un agente que solo "escribe un prompt" no es un creador de agentes: es un generador de texto.
> Lo que lo hace fiable es el **ciclo con comprobaciones**.

## Cómo funciona

```
 objetivo en lenguaje natural
          │
          ▼
   1. DISEÑAR   → el LLM propone nombre, descripción, prompt, herramientas y 3 casos de prueba
          │
          ▼
   2. VALIDAR   → reglas deterministas (sin IA): nombre válido, herramientas permitidas, sin secretos, longitudes
          │
          ▼
   3. PROBAR    → ejecuta el agente nuevo con cada caso y otro LLM lo juzga contra los criterios
          │
          ├── fallos ──► 4. CORREGIR (reescribe el prompt con los problemas) ──► vuelve a 2 (máx. N rondas)
          ▼
   5. APROBACIÓN HUMANA → usted lee el archivo final y decide si se guarda
          │
          ▼
   agents/<nombre>.md   (subagente de Claude Code)   o   skills/<nombre>/SKILL.md
```

Decisiones de diseño:
- **Mínimo privilegio:** el meta-agente pide solo las herramientas imprescindibles; las que modifican el sistema (`Bash`, `Write`, `Edit`…) generan advertencia.
- **Validación fuera del LLM:** lo que el modelo invente no llega a disco si rompe las reglas de `validator.py`.
- **Nada se guarda sin su visto bueno** (salvo `--yes`). Tampoco se sobrescribe un archivo existente sin `--force`.
- **Cada ejecución deja un informe** (`<nombre>.informe.json`) con las rondas, errores y pruebas falladas.

## Sin API key (nuevo): un agente Python que crea agentes Python

Para **diseñar** agentes ya no hace falta ninguna clave. Hay tres formas, de más a menos inteligente:

| Backend | Qué usa | API key | Qué obtiene |
|---|---|---|---|
| `ollama` | Un modelo que corre **en su computadora** ([Ollama](https://ollama.com)) | **No** | El ciclo completo: diseñar → validar → probar → corregir |
| `offline` | Nada: plantillas en Python | **No** | Un **borrador** por plantilla (clasifica su objetivo por el verbo: revisar, extraer, resumir, redactar, analizar). No entiende el objetivo: léalo y edítelo |
| `openrouter` | Modelos en la nube | Sí | Lo mismo que `ollama` |

Con `--backend auto` (por defecto) elige el primero disponible: OpenRouter si hay clave, si no Ollama si responde, si no plantillas.

Y el agente **resultante** también puede ser un programa Python (`--kind python`) que **tampoco necesita clave**:

```bash
# 1) Crear el agente (sin clave, con su Ollama local)
python -m agent_forge new "Revisa la redacción de resúmenes de tesis y marca frases ambiguas" --kind python --backend ollama
#    ...o sin ningún modelo:   --backend offline

# 2) Usarlo (un solo archivo .py, solo biblioteca estándar)
python generated/agents_py/<nombre>.py --archivo resumen.txt                 # con modelo local (Ollama)
python generated/agents_py/<nombre>.py --sin-modelo --archivo resumen.txt    # sin ningún modelo: reglas fijas
python -m agent_forge models --backend ollama                                # ver sus modelos locales
```

Cómo se mantiene seguro: **el LLM nunca escribe el código del agente**. Solo propone un *spec* (nombre, prompt, nombres
de herramientas de una lista cerrada y reglas regex). El código sale de una plantilla fija (`pyagent.py`) que incrusta
el spec como texto JSON, así que nada de lo que invente el modelo se convierte en código ejecutable. Las herramientas
(`read_file`, `list_files`, `count_words`, `find_regex`, `write_file`) están confinadas a una carpeta de trabajo;
`write_file` solo escribe dentro de `salida/` y nunca sobrescribe.

Límites que conviene saber:
- **Sin ningún modelo no hay razonamiento.** El modo `--sin-modelo` solo cuenta y aplica las reglas regex del agente; sirve para revisiones mecánicas (espacios dobles, muletillas, palabras repetidas…), no para "entender" un texto.
- Los modelos locales pequeños a veces no siguen el formato JSON de herramientas. El agente lo tolera (si responde en texto plano, lo toma como respuesta final), pero la calidad depende del modelo y de su equipo.
- Ollama es local: la interfaz web **desplegada en Streamlit Cloud no puede ver su Ollama**; use la interfaz en su propio PC (`streamlit run app.py`).

## Interfaz web (Streamlit)
```bash
pip install -r requirements.txt
streamlit run app.py
```
Panel lateral: elija **Ollama (local)**, **Sin modelo (plantillas)** u **OpenRouter**. Los dos primeros no piden API key. Con OpenRouter hay campo
para la clave (no se guarda) y lista desplegable de **todos los modelos gratuitos** del momento; los que elija se usan en cadena: si uno falla, pasa al siguiente.
El tipo **Agente Python** descarga un `.py` listo para ejecutar.
Para publicarlo en Streamlit Cloud: repositorio en GitHub, *Main file path* = `app.py`.

## Uso

```bash
pip install -r requirements.txt
python -m pytest -q                      # pruebas offline, sin API (la de la interfaz web necesita streamlit)
```

**Sin API (solo validar y generar desde un spec que usted escribió):**
```bash
python -m agent_forge render examples/revisor_apa.json --out generated
```

**Con API (el meta-agente diseña el agente), usando solo una clave de [OpenRouter](https://openrouter.ai/keys):**
```bash
export OPENROUTER_API_KEY="su-clave"                # PowerShell:  $env:OPENROUTER_API_KEY="su-clave"
python -m agent_forge new "Un agente que revise la redacción de resúmenes de tesis y marque frases ambiguas"
python -m agent_forge new "Una skill para redactar planteamientos del problema" --kind skill --rounds 3
```
**No hace falta escribir ningún modelo.** Si no indica ninguno, el programa pide a OpenRouter la lista de modelos
**gratuitos** del momento y los usa en cadena (hasta 8; cambie el tope con `--max-free`). Ningún nombre de modelo está
escrito en el código, porque los nombres cambian.

**Si un modelo falla, pasa al siguiente.** Cuando el actual da error de límite o de servidor (429, 404, 500, 402…), se agota
el tiempo, responde vacío o devuelve algo que no es JSON, el programa cambia al siguiente y se queda con el que funcione.
Si la clave es inválida (401) se detiene al instante. Si fallan todos, el error lista el motivo de cada uno.

**Poner sus modelos preferidos primero.** Use la palabra `free` como comodín para "los gratuitos":
```bash
python -m agent_forge new "tu objetivo" --model proveedor/modelo-favorito,free        # su modelo primero, luego los gratuitos
python -m agent_forge new "tu objetivo" --model modelo-1,modelo-2,modelo-3             # solo esos, en ese orden
export AGENT_FORGE_MODEL="proveedor/modelo-favorito,free"                               # lo mismo, por variable de entorno
python -m agent_forge models                                                            # ver qué gratuitos hay hoy (--all: todos)
```
Los gratuitos se ordenan alfabéticamente (no hay una calidad conocida detrás del orden): ponga primero los que prefiera.
Los modelos gratuitos suelen tener límites bajos y a veces siguen mal las instrucciones; si el ciclo falla con todos,
use `--no-tests` o añada uno de pago al final de la lista.

Opciones: `--no-tests` (solo valida; gasta menos), `--out`, `--rounds`, `--force`, `--yes`.

Para usar un subagente generado en Claude Code, copie `generated/agents/<nombre>.md` a `.claude/agents/` de su proyecto.

## Estructura
```
agent_forge/
  spec.py        plano del agente (AgentSpec)
  prompts.py     prompts del meta-agente (texto editable)
  llm.py         clientes OpenRouter y Ollama (sin SDK, solo biblioteca estándar) + extractor de JSON
  pyagent.py     plantilla fija que genera el agente como programa Python (sin API key)
  offline.py     diseñador SIN modelo: plantillas por tipo de tarea
  forge.py       el bucle diseñar → validar → probar → corregir
  validator.py   reglas deterministas
  render.py      escribe el .md / SKILL.md
  cli.py         comandos new / render
examples/        spec de ejemplo (hecho a mano) y su salida renderizada
tests/           38 pruebas con un LLM y un HTTP simulados
```

## Estado honesto
| Componente | Estado |
|---|---|
| Validador, renderizado, bucle de corrección (con LLM simulado), CLI `render` | **Probado** (38 pruebas offline) |
| Agente Python generado (herramientas, confinamiento de rutas, bucle, modo `--sin-modelo`) | **Probado**, incluso ejecutado como programa externo contra un servidor Ollama **falso** (HTTP real en localhost) |
| Cliente `OllamaClient` y el agente contra **su Ollama real** | Formato de `/api/tags` y `/api/chat` tomado de la documentación pública de Ollama; **no probado con un Ollama real**: verifíquelo con su instalación |
| Cliente OpenRouter (`new`) y cadena de modelos de respaldo | Probado solo con respuestas HTTP **simuladas** (petición, errores, cambio de modelo, clave oculta); **no probado en vivo**: verifíquelo con su clave |
| Comando `models` y la palabra `free` | Formato de la respuesta de OpenRouter tomado de su documentación pública, **sin verificar en vivo** |
| Lista `ALLOWED_TOOLS` y valores de `model` | **Verifique** con la documentación de su versión de Claude Code |
| Calidad de los agentes generados | Depende del modelo y de los criterios de prueba; **revise siempre el resultado** |

El juez de pruebas es otro LLM: puede equivocarse. Es una ayuda, no una garantía.

## Ideas para ampliar
- Que el meta-agente lea ejemplos de agentes buenos ya aprobados y los use como guía.
- Un modo "mejorar" que reciba un agente existente y sus fallos reales.
- Más herramientas para los agentes Python (hoy son 5, deliberadamente pocas), p. ej. leer .docx o PDF.
- Que el modo `offline` aprenda reglas `checks` de ejemplos aprobados.
- Acumular las pruebas falladas como conjunto de regresión.

## Licencia
MIT (puede cambiarla en `LICENSE`).
