"""Humo de la interfaz Streamlit (se omite si streamlit no está instalado)."""
from pathlib import Path
import pytest

pytest.importorskip("streamlit")
APP = str(Path(__file__).resolve().parent.parent / "app.py")
from streamlit.testing.v1 import AppTest


def fresh():
    return AppTest.from_file(APP, default_timeout=30).run()


def test_la_app_arranca_sin_excepciones_con_ollama_apagado():
    at = fresh()
    assert not at.exception
    assert any("ollama serve" in e.value for e in at.error)       # explica qué falta, sin romperse


def test_modo_sin_modelo_crea_un_agente_python():
    at = fresh()
    at.sidebar.radio[0].set_value("offline")
    at.run()
    kind = [r for r in at.sidebar.radio if r.label == "Tipo"][0]
    kind.set_value("python")
    at.run()
    at.text_area[0].set_value("Revisa la redacción de resúmenes de tesis y marca frases ambiguas")
    at.run()
    at.button[0].click()
    at.run()
    assert not at.exception, at.exception
    assert not at.error
    code = [c.value for c in at.code]
    assert any("SPEC = json.loads(" in c and "def run_agent" in c for c in code)
    assert at.session_state["res"].spec.kind == "python"


def test_openrouter_sin_clave_avisa_y_ofrece_alternativas(monkeypatch):
    import agent_forge.llm as llm
    monkeypatch.setattr(llm, "list_models", lambda free_only=True, timeout=30: ["a/1:free"])
    at = fresh()
    at.sidebar.radio[0].set_value("openrouter")
    at.run()
    at.text_area[0].set_value("un revisor")
    at.run()
    at.button[0].click()
    at.run()
    assert any("Ollama / Sin modelo" in e.value for e in at.error)
