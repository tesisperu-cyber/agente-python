#!/usr/bin/env python3
"""Agente "revisor-redaccion-resumenes-tesis" — generado por agent-forge.

Solo usa la biblioteca estándar de Python. NO necesita API key:
  * con un modelo LOCAL de Ollama (https://ollama.com):   python este_archivo.py "su tarea"
  * sin ningún modelo (solo reglas fijas y contadores):    python este_archivo.py --sin-modelo --archivo texto.txt
Ejemplos:  python este_archivo.py --archivo resumen.txt      |   type resumen.txt | python este_archivo.py
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

SPEC = json.loads('{"name": "revisor-redaccion-resumenes-tesis", "description": "Úsalo cuando el usuario pida: Revisa la redacción de resúmenes de tesis y marca frases ambiguas. Entrega una lista de hallazgos con su ubicación y una corrección propuesta.", "system_prompt": "Eres un agente especializado. Objetivo: Revisa la redacción de resúmenes de tesis y marca frases ambiguas\\n\\nTrabajo:\\n1. Lee el material que recibes completo antes de opinar.\\n2. Contrasta cada elemento con el criterio del objetivo y anota solo los incumplimientos reales.\\n3. Para cada hallazgo, cita el fragmento exacto y propone una corrección concreta.\\n\\nFormato de salida:\\nTabla con columnas: N.º | Fragmento | Problema | Corrección propuesta. Al final, una línea con el total de hallazgos.\\n\\nReglas:\\n- Trabajas solo con la información que recibes; si falta un dato, escribe «dato no proporcionado»; nunca lo inventes.\\n- Una sola responsabilidad: si te piden algo distinto del objetivo, indícalo y no lo hagas.\\n- Respondes en el idioma del usuario, con frases breves.\\n- Nunca incluyas claves, contraseñas ni datos personales en tus respuestas.", "tools": ["read_file", "count_words", "find_regex"], "checks": [{"name": "espacios-dobles", "pattern": "[ ]{2,}", "message": "Hay espacios dobles"}, {"name": "palabra-repetida", "pattern": "\\\\b(\\\\w+)\\\\s+\\\\1\\\\b", "message": "Palabra repetida seguida"}, {"name": "muletilla", "pattern": "\\\\b(?:basicamente|básicamente|obviamente|de alguna manera|en cierto modo|como que)\\\\b", "message": "Muletilla o expresión vaga"}, {"name": "etcetera", "pattern": "\\\\betc\\\\b\\\\.?", "message": "Evite «etc.»: especifique los elementos"}, {"name": "signo-sin-espacio", "pattern": "[a-záéíóúñ][,;:][A-Za-záéíóúñ]", "message": "Falta un espacio después del signo de puntuación"}]}')

WORKDIR = Path(os.getenv("AGENT_WORKDIR", ".")).resolve()
MAX_READ = 200_000


# ----------------------------------------------------------------------------------- herramientas
def _safe(path):
    """Resuelve una ruta SIEMPRE dentro de la carpeta de trabajo (bloquea ../ y rutas absolutas ajenas)."""
    p = (WORKDIR / str(path)).resolve()
    if p != WORKDIR and WORKDIR not in p.parents:
        raise ValueError("ruta fuera de la carpeta de trabajo: %s" % path)
    return p


def read_file(path):
    return _safe(path).read_text(encoding="utf-8", errors="replace")[:MAX_READ]


def list_files(pattern="*"):
    pattern = str(pattern)
    if ".." in pattern or pattern.startswith(("/", "\\")) or ":" in pattern:
        raise ValueError("patrón no permitido: %s" % pattern)
    found = sorted(p for p in WORKDIR.rglob(pattern) if p.is_file())[:200]
    return "\n".join(str(p.relative_to(WORKDIR)) for p in found) or "(sin coincidencias)"


def count_words(text):
    text = str(text)
    words = re.findall(r"\w+", text)
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    longest = max((len(re.findall(r"\w+", s)) for s in sentences), default=0)
    return json.dumps({"palabras": len(words), "frases": len(sentences), "caracteres": len(text),
                       "frase_mas_larga_en_palabras": longest}, ensure_ascii=False)


def find_regex(pattern, text):
    pattern, text = str(pattern), str(text)[:MAX_READ]
    if len(pattern) > 200:
        raise ValueError("patrón demasiado largo (máximo 200 caracteres)")
    found = [m.group(0) for m in re.finditer(pattern, text)][:50]
    return json.dumps({"coincidencias": len(found), "ejemplos": found[:20]}, ensure_ascii=False)


def write_file(path, content):
    """Solo escribe dentro de WORKDIR/salida y NUNCA sobrescribe un archivo existente."""
    base = _safe("salida")
    target = (base / str(path).lstrip("/\\")).resolve()
    if base not in target.parents:
        raise ValueError("solo se puede escribir dentro de salida/: %s" % path)
    if target.exists():
        raise ValueError("ya existe, no se sobrescribe: %s" % path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(str(content), encoding="utf-8")
    return "escrito: %s" % target.relative_to(WORKDIR)


TOOL_FUNCS = {"read_file": read_file, "list_files": list_files, "count_words": count_words,
              "find_regex": find_regex, "write_file": write_file}
TOOL_HELP = {
    "read_file": 'read_file {"path": "ruta/relativa.txt"}  -> contenido del archivo',
    "list_files": 'list_files {"pattern": "*.txt"}  -> lista de archivos',
    "count_words": 'count_words {"text": "..."}  -> palabras, frases y frase más larga',
    "find_regex": 'find_regex {"pattern": "expresión regular", "text": "..."}  -> coincidencias',
    "write_file": 'write_file {"path": "nombre.txt", "content": "..."}  -> escribe en salida/ (no sobrescribe)',
}


def call_tool(name, args):
    if name not in SPEC["tools"] or name not in TOOL_FUNCS:
        return "ERROR: herramienta no disponible: %s" % name
    try:
        return str(TOOL_FUNCS[name](**(args if isinstance(args, dict) else {})))
    except Exception as e:   # el error vuelve al modelo como texto para que pueda corregirse
        return "ERROR: %s" % e


# ------------------------------------------------------------------------------ modo SIN modelo
def run_checks(text):
    out = []
    for c in SPEC.get("checks", []):
        try:
            rx = re.compile(c["pattern"], re.IGNORECASE | re.MULTILINE)
        except re.error:
            continue
        for m in rx.finditer(text[:MAX_READ]):
            out.append({"regla": c["name"], "texto": m.group(0)[:80], "aviso": c["message"]})
    return out


def offline_report(text):
    stats = json.loads(count_words(text))
    lines = ["# %s — modo SIN MODELO (solo reglas fijas)" % SPEC["name"], "",
             "Palabras: %(palabras)s | Frases: %(frases)s | Frase más larga: %(frase_mas_larga_en_palabras)s palabras" % stats]
    if stats["frase_mas_larga_en_palabras"] > 40:
        lines.append("AVISO: hay una frase de más de 40 palabras; considere dividirla.")
    findings = run_checks(text)
    if findings:
        lines += ["", "Hallazgos (%d):" % len(findings)]
        lines += ["- [%s] «%s»: %s" % (f["regla"], f["texto"], f["aviso"]) for f in findings[:100]]
    elif SPEC.get("checks"):
        lines += ["", "Las reglas fijas no encontraron nada."]
    else:
        lines += ["", "Este agente no tiene reglas fijas. Para que razone sobre el texto use un modelo local "
                      "(instale Ollama y ejecute sin --sin-modelo)."]
    return "\n".join(lines)


# ------------------------------------------------------------------------------ modo con modelo LOCAL
def _host(h):
    h = (h or os.getenv("OLLAMA_HOST") or "http://localhost:11434").strip().rstrip("/")
    return h if h.startswith(("http://", "https://")) else "http://" + h


def pick_model(host, wanted=None):
    if wanted:
        return wanted
    try:
        with urllib.request.urlopen(host + "/api/tags", timeout=5) as r:
            models = [m["name"] for m in json.loads(r.read().decode("utf-8")).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise RuntimeError("No se pudo conectar con Ollama en %s (¿está instalado y en ejecución? Pruebe: ollama serve). "
                           "También puede usar --sin-modelo. Detalle: %s" % (host, e))
    if not models:
        raise RuntimeError("Ollama no tiene modelos descargados. Descargue uno con:  ollama pull <modelo>")
    return models[0]


def make_chat(host, model, timeout=300):
    def chat(messages):
        body = json.dumps({"model": model, "messages": messages, "stream": False,
                           "options": {"temperature": 0.2}}).encode("utf-8")
        req = urllib.request.Request(host + "/api/chat", data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError("Ollama respondió HTTP %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:200]))
        except (urllib.error.URLError, OSError) as e:
            raise RuntimeError("No se pudo conectar con Ollama en %s: %s" % (host, e))
        return data["message"]["content"]
    return chat


def extract_json(text):
    dec = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch == "{":
            try:
                obj, _ = dec.raw_decode(text[i:])
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                continue
    return None


def protocol_text():
    tools = "\n".join("- " + TOOL_HELP[t] for t in SPEC["tools"] if t in TOOL_HELP)
    return ("\n\nHERRAMIENTAS. Para usar una, responde SOLO con JSON: {\"tool\": \"nombre\", \"args\": {...}}.\n"
            "Recibirás el resultado y podrás usar otra. Cuando tengas la respuesta final, responde SOLO con JSON: "
            "{\"final\": \"tu respuesta\"}.\nHerramientas disponibles:\n" + tools)


def run_agent(task, chat, max_steps=6, log=lambda s: None):
    """Bucle del agente. 'chat(messages) -> str' es cualquier modelo (aquí, Ollama local)."""
    system = SPEC["system_prompt"] + (protocol_text() if SPEC["tools"] else "")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": task}]
    for step in range(1, max_steps + 1):
        reply = chat(messages)
        if not SPEC["tools"]:
            return reply.strip()
        obj = extract_json(reply)
        if obj is None:                     # contestó en texto plano: se toma como respuesta final
            return reply.strip()
        if "final" in obj:
            return str(obj["final"]).strip()
        name = str(obj.get("tool", ""))
        log("[paso %d] herramienta: %s" % (step, name))
        result = call_tool(name, obj.get("args"))
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": "RESULTADO de %s:\n%s" % (name, result[:4000])}]
    return "No se llegó a una respuesta final en %d pasos." % max_steps


# ---------------------------------------------------------------------------------------------- CLI
def main(argv=None):
    global WORKDIR
    ap = argparse.ArgumentParser(description=SPEC["description"])
    ap.add_argument("tarea", nargs="?", help="tarea o texto; si se omite se lee de un archivo (--archivo) o de la entrada estándar")
    ap.add_argument("--archivo", help="leer la tarea/texto desde este archivo")
    ap.add_argument("--model", default=os.getenv("AGENT_MODEL"), help="modelo de Ollama (por defecto: el primero que tenga descargado)")
    ap.add_argument("--host", default=None, help="servidor de Ollama (por defecto OLLAMA_HOST o http://localhost:11434)")
    ap.add_argument("--max-pasos", type=int, default=6)
    ap.add_argument("--sin-modelo", action="store_true", help="no usar ningún modelo: solo reglas fijas y contadores")
    ap.add_argument("--workdir", help="carpeta a la que pueden acceder las herramientas (por defecto, la actual)")
    a = ap.parse_args(argv)
    if a.workdir:
        WORKDIR = Path(a.workdir).resolve()
    if a.tarea:
        task = a.tarea
    elif a.archivo:
        task = Path(a.archivo).read_text(encoding="utf-8", errors="replace")
    elif not sys.stdin.isatty():
        task = sys.stdin.read()
    else:
        ap.error("indique la tarea, --archivo, o envíe el texto por la entrada estándar")
    if not task.strip():
        ap.error("la tarea está vacía")
    try:
        if a.sin_modelo:
            print(offline_report(task))
        else:
            host = _host(a.host)
            model = pick_model(host, a.model)
            print("(modelo local: %s)" % model, file=sys.stderr)
            print(run_agent(task, make_chat(host, model), a.max_pasos, log=lambda s: print(s, file=sys.stderr)))
    except RuntimeError as e:
        print("ERROR:", e, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
