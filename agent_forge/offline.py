"""Diseñador SIN modelo y SIN API: elige una plantilla según el verbo del objetivo y la rellena.

Honestidad: esto NO entiende el objetivo; solo lo clasifica por palabras clave (revisar, extraer, resumir, redactar,
analizar) y lo inserta en un esqueleto sensato. El resultado es un BORRADOR que usted debe leer y editar. Para un diseño
que sí interprete el objetivo, use un modelo local (backend ollama). Las plantillas son texto: edítelas aquí."""
from __future__ import annotations
import re
import unicodedata
from .forge import ForgeResult
from .spec import AgentSpec
from .validator import validate, errors

STOP = set("""un una unos unas el la los las de del al y o u e en con sin por para que se su sus mi mis lo le les es son
ser este esta estos estas ese esa eso como mas muy tambien cada todo toda todos todas sobre entre hacia desde hasta
agente agentes skill skills programa python crear crea cree""".split())

# (nombre, raíces del verbo, entrega, pasos, formato de salida, herramientas python, herramientas subagente, reglas fijas)
GENERIC_CHECKS = [
    {"name": "espacios-dobles", "pattern": r"[ ]{2,}", "message": "Hay espacios dobles"},
    {"name": "palabra-repetida", "pattern": r"\b(\w+)\s+\1\b", "message": "Palabra repetida seguida"},
    {"name": "muletilla", "pattern": r"\b(?:basicamente|básicamente|obviamente|de alguna manera|en cierto modo|como que)\b",
     "message": "Muletilla o expresión vaga"},
    {"name": "etcetera", "pattern": r"\betc\b\.?", "message": "Evite «etc.»: especifique los elementos"},
    {"name": "signo-sin-espacio", "pattern": r"[a-záéíóúñ][,;:][A-Za-záéíóúñ]",
     "message": "Falta un espacio después del signo de puntuación"},
]

ARCHETYPES = {
    "revisor": dict(
        stems=("revis", "corrig", "verific", "valid", "audit", "control", "detect", "marc", "chequ"),
        entrega="una lista de hallazgos con su ubicación y una corrección propuesta",
        pasos=["Lee el material que recibes completo antes de opinar.",
               "Contrasta cada elemento con el criterio del objetivo y anota solo los incumplimientos reales.",
               "Para cada hallazgo, cita el fragmento exacto y propone una corrección concreta."],
        salida="Tabla con columnas: N.º | Fragmento | Problema | Corrección propuesta. Al final, una línea con el total de hallazgos.",
        py_tools=["read_file", "count_words", "find_regex"], sub_tools=["Read", "Grep"], checks=GENERIC_CHECKS),
    "extractor": dict(
        stems=("extra", "list", "identific", "busc", "localiz", "recopil", "clasific", "recog"),
        entrega="los elementos pedidos, uno por línea, con su origen",
        pasos=["Lee el material completo.",
               "Identifica solo los elementos que cumplen el objetivo; ignora lo demás.",
               "Devuelve cada elemento junto con el fragmento o archivo del que sale."],
        salida="Lista numerada: elemento — origen. Si no hay ninguno, dilo en una línea.",
        py_tools=["read_file", "list_files", "find_regex"], sub_tools=["Read", "Grep", "Glob"], checks=[]),
    "resumidor": dict(
        stems=("resum", "sintetiz", "condens", "abrevi"),
        entrega="un resumen fiel y breve, con las ideas principales",
        pasos=["Lee el material completo.",
               "Identifica las ideas principales y los datos imprescindibles.",
               "Redacta el resumen con tus palabras, sin añadir información que no esté en el material."],
        salida="Un párrafo de 3 a 5 frases y, debajo, hasta 5 viñetas con los datos clave.",
        py_tools=["read_file", "count_words"], sub_tools=["Read"], checks=[]),
    "redactor": dict(
        stems=("redact", "escrib", "genera", "elabor", "crea", "prepar", "compon"),
        entrega="un borrador listo para revisar",
        pasos=["Confirma con lo que recibes el propósito, el público y el tono.",
               "Estructura el texto antes de escribirlo.",
               "Redacta el borrador y marca entre corchetes los datos que falten, sin inventarlos."],
        salida="El texto final, con títulos solo si el objetivo lo pide, y una lista breve de datos pendientes.",
        py_tools=["read_file"], sub_tools=["Read"], checks=[]),
    "analista": dict(
        stems=("analiz", "compar", "evalu", "interpret", "diagnostic", "estudi", "calcul"),
        entrega="un análisis con hallazgos y su evidencia",
        pasos=["Lee el material completo y separa los hechos de las interpretaciones.",
               "Analiza según el objetivo, apoyando cada conclusión en un dato del material.",
               "Indica los límites del análisis y qué información adicional haría falta."],
        salida="Secciones: Hallazgos (con evidencia) | Límites | Siguiente paso recomendado.",
        py_tools=["read_file", "count_words"], sub_tools=["Read"], checks=[]),
}
DEFAULT = "analista"


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in t if unicodedata.category(c) != "Mn")


def classify(goal: str) -> tuple[str, str | None]:
    """Devuelve (arquetipo, palabra-verbo). Gana el verbo que aparece PRIMERO en el objetivo:
    en 'revise la redacción de resúmenes' manda 'revise', no 'redacción' ni 'resúmenes'."""
    words = re.findall(r"[a-z0-9]+", _norm(goal))
    for w in words:
        for name, a in ARCHETYPES.items():
            if any(w.startswith(s) for s in a["stems"]):
                return name, w
    return DEFAULT, None


def make_name(goal: str, archetype: str, verb: str | None) -> str:
    words = [w for w in re.findall(r"[a-z0-9]+", _norm(goal)) if w != verb and w not in STOP and len(w) > 2]
    name = "-".join([archetype] + words[:3])[:40].strip("-")
    return name if len(name) >= 3 else f"{archetype}-general"


def design_offline(goal: str, kind: str = "python") -> AgentSpec:
    goal_one = " ".join(goal.split())[:300]
    arch_name, verb = classify(goal_one)
    a = ARCHETYPES[arch_name]
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(a["pasos"], 1))
    prompt = (f"Eres un agente especializado. Objetivo: {goal_one}\n\nTrabajo:\n{steps}\n\nFormato de salida:\n{a['salida']}\n\n"
              "Reglas:\n- Trabajas solo con la información que recibes; si falta un dato, escribe «dato no proporcionado»; nunca lo inventes.\n"
              "- Una sola responsabilidad: si te piden algo distinto del objetivo, indícalo y no lo hagas.\n"
              "- Respondes en el idioma del usuario, con frases breves.\n"
              "- Nunca incluyas claves, contraseñas ni datos personales en tus respuestas.")
    tools = {"python": a["py_tools"], "subagent": a["sub_tools"]}.get(kind, [])
    return AgentSpec(
        name=make_name(goal_one, arch_name, verb),
        description=f"Úsalo cuando el usuario pida: {goal_one[:250]}. Entrega {a['entrega']}.",
        system_prompt=prompt, kind=kind, tools=list(tools),
        checks=[dict(c) for c in a["checks"]] if kind == "python" else [])


def forge_offline(goal: str, kind: str = "python") -> ForgeResult:
    spec = design_offline(goal, kind)
    issues = validate(spec)
    errs = errors(issues)
    rounds = [{"round": 0, "mode": "sin modelo (plantilla)", "errors": [i.msg for i in errs], "test_failures": []}]
    return ForgeResult(spec, passed=not errs, issues=issues, rounds=rounds, tested=False)
