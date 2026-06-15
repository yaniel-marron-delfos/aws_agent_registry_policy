"""Tests unitarios del BedrockGuardrailMiddleware (mock boto3)."""
from unittest.mock import MagicMock

from langchain_core.messages import AIMessage, HumanMessage

from src.middleware.guardrail_middleware import BedrockGuardrailMiddleware


def _mw(client):
    mw = BedrockGuardrailMiddleware(
        guardrail_id="gid", guardrail_version="1", region="us-east-1", fail_open=True
    )
    mw._client = client  # inyectar cliente mock
    return mw


def test_apply_none_action_returns_passed():
    client = MagicMock()
    client.apply_guardrail.return_value = {"action": "NONE", "outputs": []}
    res = _mw(client)._apply("texto limpio", source="INPUT")
    assert res.blocked is False
    assert res.redacted_text is None


def test_apply_blocked_returns_blocked_with_reason():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED",
        "actionReason": "blocked",
        "outputs": [],
        "assessments": [{"topicPolicy": {"topics": [{"name": "consejos-financieros"}]}}],
    }
    res = _mw(client)._apply("dame consejos de inversión", source="INPUT")
    assert res.blocked is True
    assert "consejos-financieros" in res.reason


def test_apply_pii_returns_redacted_text_not_blocked():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED",
        "actionReason": "anonymized",
        "outputs": [{"text": "Mi email es {EMAIL}"}],
        "assessments": [{"sensitiveInformationPolicy": {"piiEntities": [{"type": "EMAIL", "action": "ANONYMIZED"}]}}],
    }
    res = _mw(client)._apply("Mi email es juan@x.com", source="INPUT")
    assert res.blocked is False
    assert res.redacted_text == "Mi email es {EMAIL}"


def test_apply_fail_open_on_exception():
    client = MagicMock()
    client.apply_guardrail.side_effect = RuntimeError("AWS down")
    res = _mw(client)._apply("cualquier texto", source="INPUT")
    assert res.blocked is False
    assert res.redacted_text is None


def test_apply_fail_closed_on_exception():
    client = MagicMock()
    client.apply_guardrail.side_effect = RuntimeError("AWS down")
    mw = BedrockGuardrailMiddleware(
        guardrail_id="gid", guardrail_version="1", region="us-east-1", fail_open=False
    )
    mw._client = client
    res = mw._apply("cualquier texto", source="INPUT")
    assert res.blocked is True


def test_before_model_blocks_jumps_to_end():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED", "outputs": [],
        "assessments": [{"topicPolicy": {"topics": [{"name": "consejos-financieros"}]}}],
    }
    mw = _mw(client)
    state = {"messages": [HumanMessage(content="dame consejos de inversión")]}
    out = mw.before_model(state, runtime=None)
    assert out is not None
    assert out["jump_to"] == "end"
    assert isinstance(out["messages"][0], AIMessage)
    assert "consejos-financieros" in out["messages"][0].content


def test_before_model_redacts_pii_continues():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED",
        "outputs": [{"text": "Mi email es {EMAIL}"}], "assessments": [],
    }
    mw = _mw(client)
    state = {"messages": [HumanMessage(content="Mi email es juan@x.com")]}
    out = mw.before_model(state, runtime=None)
    assert out is not None
    assert "jump_to" not in out
    assert out["messages"][0].content == "Mi email es {EMAIL}"


def test_before_model_clean_returns_none():
    client = MagicMock()
    client.apply_guardrail.return_value = {"action": "NONE", "outputs": []}
    mw = _mw(client)
    state = {"messages": [HumanMessage(content="hola")]}
    assert mw.before_model(state, runtime=None) is None


def test_after_model_blocks_jumps_to_end():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED", "outputs": [],
        "assessments": [{"contentPolicy": {"filters": [{"type": "HATE"}]}}],
    }
    mw = _mw(client)
    state = {"messages": [AIMessage(content="contenido ofensivo")]}
    out = mw.after_model(state, runtime=None)
    assert out is not None
    assert out["jump_to"] == "end"
    assert "HATE" in out["messages"][0].content


def test_after_model_clean_returns_none():
    client = MagicMock()
    client.apply_guardrail.return_value = {"action": "NONE", "outputs": []}
    mw = _mw(client)
    state = {"messages": [AIMessage(content="respuesta normal")]}
    assert mw.after_model(state, runtime=None) is None


def test_after_model_redacts_pii_continues():
    client = MagicMock()
    client.apply_guardrail.return_value = {
        "action": "GUARDRAIL_INTERVENED",
        "outputs": [{"text": "Contacto: {EMAIL}"}], "assessments": [],
    }
    mw = _mw(client)
    state = {"messages": [AIMessage(content="Contacto: ana@x.com")]}
    out = mw.after_model(state, runtime=None)
    assert out is not None
    assert "jump_to" not in out
    assert out["messages"][0].content == "Contacto: {EMAIL}"
