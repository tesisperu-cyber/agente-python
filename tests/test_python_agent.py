"""Pruebas del flujo SIN API KEY: agentes Python generados, cliente Ollama, modo sin modelo y CLI.
El 'Ollama' de las pruebas es un servidor HTTP real en localhost con respuestas guionadas."""
import importlib.util
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from agent_forge import cli, llm, offline
from agent_forge.forge import forge
from agent_forge.llm import OllamaClient, ollama_models
from agent_forge.pyagent import render_python, module_name
from agent_forge.render import write, output_path
from agent_forge.spec import AgentSpec
from agent_forge.validator import validate, errors

ROOT = Path(__file__).resolve().parent.parent


def spec_py(**kw):
    base = dict(name="revisor-demo", kind="python",
                description="Revisa textos cortos y marca problemas de redacción para corregirlos.",
                system_prompt="Eres un revisor de redacción. " * 8, tools=["read_file", "count_words"], checks=[])
    base.update(kw)
    return AgentSpec(**base)


def load_module(spec, tmp_path):
    p = write(spec, tmp_path)
    s = importlib.util.spec_from_file_location("agente_generado", p)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m, p


# ---------------------------------------------------------------- servidor Ollama falso (HTTP real)
class FakeOllama:
    def __init__(self, models=("modelo-a",), chat_replies=()):
        self.models, self.replies, self.requests = list(models), list(chat_replies), []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                self._send(200, {"models": [{"name": m} for m in outer.models]})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                r = outer.replies.pop(0) if outer.replies else "{\"final\": \"sin guion\"}"
                if isinstance(r, tuple):                       # (código, mensaje) = error simulado
                    return self._send(r[0], {"error": r[1]})
                self._send(200, {"message": {"role": "assistant", "content": r}})

        self.srv = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def ollama():
    made = []

    def make(**kw):
        f = FakeOllama(**kw)
        made.append(f)
        return f
    yield make
    for f in made:
        f.close()


# ------------------------------------------------------------------------------------ generación
def test_el_spec_hostil_no_se_convierte_en_codigo(tmp_path):
    hostil = ('"""\n\'\'\'\\n\\x \\N{ \nimport os; os.system("echo pwn")\n@@SPEC@@ @@NAME@@ '
              'ñandú 日本語 \x00'.replace("\x00", "") + " relleno" * 30)
    m, p = load_module(spec_py(system_prompt=hostil, description="Descripción con \"comillas\" y \\ barras. " * 2), tmp_path)
    assert m.SPEC["system_prompt"] == hostil          # llega intacto, como DATO
    compile(p.read_text(encoding="utf-8"), str(p), "exec")


def test_no_genera_codigo_con_nombre_invalido():
    with pytest.raises(ValueError):
        render_python(spec_py(name='x"""; import os'))


def test_ruta_de_salida_python(tmp_path):
    assert output_path(spec_py(), tmp_path) == tmp_path / "agents_py" / "revisor_demo.py"
    assert module_name(spec_py()) == "revisor_demo"


def test_no_sobrescribe_sin_force(tmp_path):
    write(spec_py(), tmp_path)
    with pytest.raises(FileExistsError):
        write(spec_py(), tmp_path)
    write(spec_py(), tmp_path, force=True)


# ------------------------------------------------------------------------------------- herramientas
def test_herramientas_confinadas_a_la_carpeta(tmp_path, monkeypatch):
    m, _ = load_module(spec_py(tools=["read_file", "write_file", "list_files"]), tmp_path)
    work = tmp_path / "trabajo"
    work.mkdir()
    (work / "a.txt").write_text("hola", encoding="utf-8")
    (tmp_path / "secreto.txt").write_text("no", encoding="utf-8")
    monkeypatch.setattr(m, "WORKDIR", work.resolve())
    assert m.call_tool("read_file", {"path": "a.txt"}) == "hola"
    assert m.call_tool("read_file", {"path": "../secreto.txt"}).startswith("ERROR")
    assert m.call_tool("read_file", {"path": str(tmp_path / "secreto.txt")}).startswith("ERROR")
    assert m.call_tool("list_files", {"pattern": "../*"}).startswith("ERROR")
    assert "a.txt" in m.call_tool("list_files", {"pattern": "*.txt"})
    assert m.call_tool("write_file", {"path": "x.txt", "content": "1"}).startswith("escrito")
    assert (work / "salida" / "x.txt").exists()
    assert m.call_tool("write_file", {"path": "x.txt", "content": "2"}).startswith("ERROR")   # no sobrescribe
    for evil in ("../fuera.txt", "../../fuera.txt", "sub/../../fuera.txt"):
        assert m.call_tool("write_file", {"path": evil, "content": "2"}).startswith("ERROR"), evil
    assert not (work / "fuera.txt").exists() and not (work.parent / "fuera.txt").exists()
    assert m.call_tool("write_file", {"path": "sub/ok.txt", "content": "3"}).startswith("escrito")   # subcarpetas dentro de salida/ sí


def test_herramienta_no_habilitada_se_rechaza(tmp_path):
    m, _ = load_module(spec_py(tools=["count_words"]), tmp_path)
    assert "no disponible" in m.call_tool("write_file", {"path": "a", "content": "b"})
    assert "no disponible" in m.call_tool("os.system", {})


def test_bucle_del_agente_usa_herramienta_y_responde(tmp_path, monkeypatch):
    m, _ = load_module(spec_py(), tmp_path)
    replies = iter(['{"tool": "count_words", "args": {"text": "uno dos tres. cuatro"}}',
                    '{"final": "Tiene 4 palabras"}'])
    seen = []
    out = m.run_agent("cuenta", lambda msgs: (seen.append(msgs), next(replies))[1])
    assert out == "Tiene 4 palabras"
    assert '"palabras": 4' in seen[1][-1]["content"]                  # el resultado volvió al modelo
    assert "HERRAMIENTAS" in seen[0][0]["content"]                    # el protocolo lo añade la plantilla


def test_bucle_respuesta_en_texto_plano_y_limite_de_pasos(tmp_path):
    m, _ = load_module(spec_py(), tmp_path)
    assert m.run_agent("x", lambda msgs: "respuesta directa") == "respuesta directa"
    assert "No se llegó" in m.run_agent("x", lambda msgs: '{"tool": "count_words", "args": {"text": "a"}}', max_steps=3)


def test_sin_herramientas_no_se_anade_protocolo(tmp_path):
    m, _ = load_module(spec_py(tools=[]), tmp_path)
    seen = []
    assert m.run_agent("x", lambda msgs: (seen.append(msgs), "ok")[1]) == "ok"
    assert "HERRAMIENTAS" not in seen[0][0]["content"]


# --------------------------------------------------------------------------------- modo sin modelo
def test_modo_sin_modelo_ejecuta_como_programa_externo(tmp_path):
    res = offline.forge_offline("Revisa la redacción de resúmenes y marca frases ambiguas", "python")
    p = write(res.spec, tmp_path)
    r = subprocess.run([sys.executable, str(p), "--sin-modelo", "Esto es  basicamente un texto, etc. que que falla"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0
    for frag in ("SIN MODELO", "espacios-dobles", "palabra-repetida", "muletilla", "etcetera"):
        assert frag in r.stdout


def test_sin_modelo_y_sin_reglas_lo_dice_con_honestidad(tmp_path):
    m, _ = load_module(spec_py(checks=[]), tmp_path)
    assert "no tiene reglas fijas" in m.offline_report("Un texto cualquiera.")


# ------------------------------------------------------------------------------- cliente Ollama real
def test_ollama_lista_modelos_y_los_usa_por_defecto(ollama, monkeypatch):
    monkeypatch.delenv("AGENT_FORGE_MODEL", raising=False)
    f = ollama(models=("b:1", "a:2"))
    assert ollama_models(f.url) == ["a:2", "b:1"]
    assert OllamaClient(host=f.url).models == ["a:2", "b:1"]


def test_ollama_peticion_sin_clave_y_respuesta(ollama, monkeypatch):
    monkeypatch.delenv("AGENT_FORGE_MODEL", raising=False)
    f = ollama(chat_replies=["hola"])
    assert OllamaClient("m:1", host=f.url).complete("SYS", "USR", max_tokens=33) == "hola"
    body = f.requests[0]
    assert body["model"] == "m:1" and body["stream"] is False and body["options"]["num_predict"] == 33
    assert body["messages"] == [{"role": "system", "content": "SYS"}, {"role": "user", "content": "USR"}]


def test_ollama_pasa_al_siguiente_modelo_si_falla(ollama, monkeypatch):
    monkeypatch.delenv("AGENT_FORGE_MODEL", raising=False)
    f = ollama(chat_replies=[(404, "model not found"), "desde el segundo"])
    c = OllamaClient("malo,bueno", host=f.url, log=lambda s: None)
    assert c.complete("s", "u") == "desde el segundo" and c.model == "bueno"


def test_ollama_apagado_da_error_claro():
    with pytest.raises(RuntimeError, match="ollama serve"):
        OllamaClient(host="http://127.0.0.1:9")


def test_ollama_sin_modelos_descargados(ollama, monkeypatch):
    monkeypatch.delenv("AGENT_FORGE_MODEL", raising=False)
    with pytest.raises(RuntimeError, match="ollama pull"):
        OllamaClient(host=ollama(models=()).url)


# ------------------------------------------------- el agente generado, contra un Ollama (falso) real
def test_agente_generado_de_punta_a_punta_con_ollama(ollama, tmp_path):
    f = ollama(models=("m:1",), chat_replies=['{"tool": "read_file", "args": {"path": "nota.txt"}}',
                                              '{"final": "Revisado: 1 problema"}'])
    (tmp_path / "nota.txt").write_text("texto de prueba", encoding="utf-8")
    p = write(spec_py(tools=["read_file"]), tmp_path / "out")
    r = subprocess.run([sys.executable, str(p), "revisa nota.txt", "--workdir", str(tmp_path)],
                       capture_output=True, text=True, timeout=30, env={"OLLAMA_HOST": f.url, "PATH": ""})
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "Revisado: 1 problema"
    assert "texto de prueba" in f.requests[1]["messages"][-1]["content"]   # leyó el archivo y se lo dio al modelo
    assert f.requests[0]["model"] == "m:1"                                 # eligió el modelo instalado


def test_agente_generado_con_ollama_apagado_sale_con_error_claro(tmp_path):
    p = write(spec_py(), tmp_path)
    r = subprocess.run([sys.executable, str(p), "hola", "--host", "http://127.0.0.1:9"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 3 and "--sin-modelo" in r.stderr and "Traceback" not in r.stderr


# ----------------------------------------------------------------- el META-agente con modelo local
class Scripted:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, system, user, max_tokens=2500):
        self.calls.append((system, user))
        return self.replies.pop(0)


def test_forge_python_usa_el_prompt_de_python_y_acepta_checks():
    design = json.dumps({"name": "revisor-ejemplo", "description": "Revisa textos y marca errores frecuentes de redacción.",
                         "system_prompt": "Eres un revisor de redacción. " * 8, "tools": ["read_file", "find_regex"],
                         "checks": [{"name": "etc", "pattern": r"\betc\b", "message": "evite etc."}],
                         "tests": []})
    c = Scripted(design)
    res = forge("revisor", c, kind="python", do_tests=False)
    assert res.passed and res.spec.kind == "python" and res.spec.checks[0]["name"] == "etc"
    assert "PROGRAMA PYTHON" in c.calls[0][0]
    render_python(res.spec)


def test_forge_python_rechaza_herramientas_de_claude_code():
    bad = json.dumps({"name": "revisor-ejemplo", "description": "Revisa textos y marca errores frecuentes de redacción.",
                      "system_prompt": "Eres un revisor de redacción. " * 8, "tools": ["Bash"]})
    res = forge("x", Scripted(bad), kind="python", max_rounds=0, do_tests=False)
    assert not res.passed and any("no permitidas" in i.msg for i in errors(res.issues))


# ----------------------------------------------------------------------------------- validador
def test_validador_python():
    assert not errors(validate(spec_py()))
    assert any("no permitidas" in i.msg for i in errors(validate(spec_py(tools=["Bash"]))))
    assert any("write_file" in i.msg for i in validate(spec_py(tools=["write_file"])) if i.level == "warning")
    assert any("inválida" in i.msg for i in errors(validate(spec_py(checks=[{"name": "a", "pattern": "(", "message": "m"}]))))
    assert any("incompleta" in i.msg for i in errors(validate(spec_py(checks=[{"name": "a", "pattern": "x"}]))))
    assert any("largo" in i.msg for i in errors(validate(spec_py(checks=[{"name": "a", "pattern": "x" * 201, "message": "m"}]))))
    many = [{"name": f"r{i}", "pattern": "x", "message": "m"} for i in range(21)]
    assert any("demasiadas" in i.msg for i in errors(validate(spec_py(checks=many))))


# ------------------------------------------------------------------------------- diseñador offline
@pytest.mark.parametrize("goal,expected", [
    ("Un agente que revise la redacción de resúmenes de tesis", "revisor"),
    ("Extrae las citas APA de un documento", "extractor"),
    ("Quiero resumir artículos científicos", "resumidor"),
    ("Redacta cartas de presentación", "redactor"),
    ("Analiza encuestas de satisfacción", "analista"),
    ("hacer algo raro", "analista"),
])
def test_clasificacion_por_el_primer_verbo(goal, expected):
    assert offline.classify(goal)[0] == expected


@pytest.mark.parametrize("kind", ["python", "subagent", "skill"])
@pytest.mark.parametrize("goal", ["Revisa la ortografía", "x", "Extrae tablas de PDFs y guárdalas ordenadas por fecha de publicación original en carpetas " * 5,
                                  "¡¡¡???", "Resume actas de reuniones"])
def test_offline_siempre_produce_un_agente_valido(goal, kind):
    res = offline.forge_offline(goal, kind)
    assert res.passed and not res.tested, [i.msg for i in res.issues]
    if kind == "python":
        render_python(res.spec)


# ---------------------------------------------------------------------------------------- CLI
def run_cli(*args):
    return cli.main(list(args))


def test_cli_offline_guarda_agente_python_y_informe(tmp_path, capsys):
    rc = run_cli("new", "Revisa la redacción de resúmenes", "--kind", "python", "--backend", "offline", "--out", str(tmp_path), "--yes")
    assert rc == 0
    files = list((tmp_path / "agents_py").glob("*.py"))
    assert len(files) == 1
    informe = json.loads(next((tmp_path / "agents_py").glob("*.informe.json")).read_text(encoding="utf-8"))
    assert informe["backend"] == "offline" and informe["tested"] is False
    assert "SIN pruebas" in capsys.readouterr().out


def test_cli_auto_sin_clave_ni_ollama_cae_a_plantillas(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(llm, "ollama_models", lambda host=None, timeout=5: (_ for _ in ()).throw(RuntimeError("apagado")))
    assert run_cli("new", "Resume actas", "--kind", "python", "--out", str(tmp_path), "--yes") == 0
    assert "Backend: offline" in capsys.readouterr().out


def test_cli_auto_prefiere_ollama_local_antes_que_nada(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr(llm, "ollama_models", lambda host=None, timeout=5: ["m:1"])
    args = cli.argparse.Namespace(backend="auto", host=None)
    assert cli.pick_backend(args) == "ollama"


def test_cli_auto_usa_openrouter_solo_si_hay_clave(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert cli.pick_backend(cli.argparse.Namespace(backend="auto", host=None)) == "openrouter"
    assert cli.pick_backend(cli.argparse.Namespace(backend="ollama", host=None)) == "ollama"


def test_cli_new_con_ollama_de_punta_a_punta(ollama, tmp_path, monkeypatch):
    monkeypatch.delenv("AGENT_FORGE_MODEL", raising=False)
    design = json.dumps({"name": "revisor-ejemplo", "description": "Revisa textos y marca errores frecuentes de redacción.",
                         "system_prompt": "Eres un revisor de redacción. " * 8, "tools": ["read_file"], "checks": [], "tests": []})
    f = ollama(models=("m:1",), chat_replies=[design])
    rc = run_cli("new", "un revisor", "--kind", "python", "--backend", "ollama", "--host", f.url,
                 "--no-tests", "--out", str(tmp_path), "--yes")
    assert rc == 0 and (tmp_path / "agents_py" / "revisor_ejemplo.py").exists()


def test_cli_models_ollama(ollama, capsys):
    f = ollama(models=("x:1", "y:2"))
    assert run_cli("models", "--backend", "ollama", "--host", f.url) == 0
    assert "x:1" in capsys.readouterr().out


def test_render_sin_ia_de_un_spec_python(tmp_path):
    spec = json.loads((ROOT / "examples" / "revisor_apa.json").read_text(encoding="utf-8"))
    spec.update(kind="python", tools=["read_file", "find_regex"], model=None)
    f = tmp_path / "s.json"
    f.write_text(json.dumps(spec), encoding="utf-8")
    assert run_cli("render", str(f), "--kind", "python", "--out", str(tmp_path / "o")) == 0
    assert (tmp_path / "o" / "agents_py" / "revisor_apa7.py").exists()
