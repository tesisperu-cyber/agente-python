"""Interfaz web (Streamlit) de agent-forge. Tres formas de trabajar, dos de ellas SIN API key:
  · Ollama (modelo local, sin API key) · Sin modelo (plantillas) · OpenRouter (con API key).
Ciclo DISEÑAR -> VALIDAR -> PROBAR -> CORREGIR con aprobación humana final.
Ejecutar:  streamlit run app.py     (Streamlit Cloud: Main file path = app.py)"""
from __future__ import annotations
import json
import streamlit as st
from agent_forge.forge import forge
from agent_forge.llm import OpenRouterClient, OllamaClient, AuthError, list_models, ollama_models
from agent_forge.offline import forge_offline
from agent_forge.render import render, output_path
from agent_forge.validator import errors, validate, ALLOWED_TOOLS, PY_TOOLS

st.set_page_config(page_title="agent-forge", page_icon="🛠️", layout="wide")
st.title("CREACIONES PYBOT")
st.title("🛠️ Agente-Python : un Agente que crea Agentes Pythons")
st.caption("Diseña, valida, prueba y corrige un agente. Usted lo revisa y decide si lo descarga. "
           "Nada se guarda en el servidor.")


@st.cache_data(ttl=600, show_spinner="Consultando modelos gratuitos de OpenRouter…")
def free_models() -> list:
    return list_models(free_only=True)


BACKENDS = {"ollama": "Ollama — modelo local (sin API key)",
            "offline": "Sin modelo — plantillas (sin API key)",
            "openrouter": "OpenRouter (con API key)"}

with st.sidebar:
    backend = st.radio("¿Con qué diseño el agente?", list(BACKENDS), format_func=BACKENDS.get)
    api_key, chosen, host, max_free = "", [], "", 8
    if backend == "openrouter":
        st.header("OpenRouter")
        api_key = st.text_input("API key de OpenRouter", type="password", placeholder="sk-or-v1-…",
                                help="Cree una en https://openrouter.ai/keys. Solo se usa en esta sesión; no se guarda.")
        if st.button("🔄 Actualizar lista de modelos"):
            free_models.clear()
        try:
            models = free_models()
            st.success(f"{len(models)} modelos gratuitos disponibles")
        except RuntimeError as e:
            models = []
            st.error(f"No se pudo obtener la lista: {e}")
        chosen = st.multiselect(
            "Modelos gratuitos (en orden de preferencia)", models, default=models[:3],
            help="Si uno falla (límite, error, respuesta vacía) se pasa al siguiente. "
                 "Si no elige ninguno se usan los gratuitos que OpenRouter liste.")
        max_free = st.slider("Máx. gratuitos si no elige ninguno", 1, 15, 8)
    elif backend == "ollama":
        st.header("Ollama (local)")
        st.caption("Funciona cuando esta app corre en SU computadora junto a Ollama. "
                   "En Streamlit Cloud no puede ver su Ollama local.")
        host = st.text_input("Servidor de Ollama", value="http://localhost:11434")
        try:
            local = ollama_models(host)
            st.success(f"{len(local)} modelo(s) descargado(s)") if local else st.warning("Sin modelos: ollama pull <modelo>")
        except RuntimeError as e:
            local = []
            st.error(str(e))
        chosen = st.multiselect("Modelos locales (en orden de preferencia)", local, default=local[:1])
    else:
        st.info("Sin modelo: el diseño sale de una plantilla según el verbo de su objetivo. "
                "Es un BORRADOR que usted debe leer y editar.")
    st.header("Opciones")
    KIND_LABELS = {"python": "Agente Python (.py, corre sin API key)", "subagent": "Subagente de Claude Code", "skill": "Skill"}
    kind = st.radio("Tipo", list(KIND_LABELS), format_func=KIND_LABELS.get)
    rounds = st.slider("Rondas máximas de corrección", 0, 5, 2, disabled=backend == "offline")
    do_tests = st.checkbox("Ejecutar pruebas (gasta más llamadas)", value=True, disabled=backend == "offline")

goal = st.text_area("¿Qué debe hacer el agente?", height=120,
                    placeholder="Un agente que revise la redacción de resúmenes de tesis y marque frases ambiguas")

if st.button("Crear agente", type="primary", disabled=not goal.strip()):
    if backend == "openrouter" and not api_key.strip():
        st.error("Escriba su API key de OpenRouter en el panel lateral (o elija Ollama / Sin modelo, que no la piden).")
    else:
        try:
            with st.status("Trabajando…", expanded=True) as status:
                def log(msg: str) -> None:
                    st.write(msg)
                if backend == "offline":
                    res = forge_offline(goal.strip(), kind=kind)
                else:
                    if backend == "ollama":
                        client = OllamaClient(chosen or None, host=host, log=log)
                    else:
                        client = OpenRouterClient(chosen or None, api_key=api_key.strip(), log=log, max_free=max_free)
                    st.write("Modelos en uso: " + ", ".join(client.models))
                    res = forge(goal.strip(), client, kind=kind, max_rounds=rounds, do_tests=do_tests, log=log)
                status.update(label="Listo", state="complete")
            st.session_state[("res")], st.session_state["goal"] = res, goal.strip()
        except AuthError as e:
            st.error(f"Clave rechazada por OpenRouter: {e}")
        except (RuntimeError, ValueError) as e:
            st.error(str(e))

res = st.session_state.get("res")
if res:
    st.divider()
    if res.spec.kind in ("subagent", "python"):
        allowed_tools = ALLOWED_TOOLS if res.spec.kind == "subagent" else PY_TOOLS
        invalid = [t for t in res.spec.tools if t not in allowed_tools]
        if invalid:
            st.info(f"El modelo pidió herramientas que no existen ({', '.join(invalid)}). "
                    "Elija abajo las herramientas correctas y el agente se vuelve a validar.")
        picked = st.multiselect("Herramientas del agente (mínimo privilegio)", sorted(allowed_tools),
                                default=[t for t in res.spec.tools if t in allowed_tools],
                                key=f"tools_{res.spec.name}_{id(res)}")
        res.spec.tools = picked
    res.issues = validate(res.spec)          # se revalida en vivo con lo que usted edite
    errs = errors(res.issues)
    if res.passed or not errs:
        st.success(("APROBADO por validación y pruebas" if res.tested else "Validado (SIN pruebas de comportamiento)")
                   if res.passed else "Sin errores de validación (revise las advertencias)")
    else:
        st.warning("No superó todas las comprobaciones: revíselo con cuidado antes de usarlo.")
    left, right = st.columns([3, 2])
    with left:
        text = render(res.spec)
        st.subheader(res.spec.name)
        st.code(text, language="python" if res.spec.kind == "python" else "markdown")
    with right:
        st.subheader("Validación")
        for i in res.issues:
            (st.error if i.level == "error" else st.warning)(i.msg)
        if not res.issues:
            st.info("Sin observaciones.")
        with st.expander("Rondas (auditoría)"):
            st.json(res.rounds)
    fname = output_path(res.spec, ".").as_posix().lstrip("./")
    st.markdown("**Aprobación humana:** si el agente le convence, descárguelo.")
    c1, c2 = st.columns(2)
    c1.download_button("✅ Aprobar y descargar", text, file_name=fname.split("/")[-1] if res.spec.kind != "skill" else "SKILL.md",
                       disabled=bool(errs), help="Deshabilitado si hay errores de validación." if errs else None)
    c2.download_button("Informe (JSON)", json.dumps({"goal": st.session_state.get("goal"), "backend": backend, "passed": res.passed,
                                                     "tested": res.tested, "rounds": res.rounds}, ensure_ascii=False, indent=2),
                       file_name=f"{res.spec.name}.informe.json")
    if res.spec.kind == "skill":
        st.caption(f"Guárdelo en su proyecto como: {fname}")
    elif res.spec.kind == "python":
        st.caption(f"Ejecútelo SIN modelo:  python {fname.split('/')[-1]} --sin-modelo --archivo texto.txt   ·   "
                   f"con Ollama local:  python {fname.split('/')[-1]} \"su tarea\"")
    else:
        st.caption(f"Guárdelo en su proyecto como: {fname}  (carpeta .claude/agents/ de Claude Code)")
