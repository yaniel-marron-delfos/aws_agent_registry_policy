"""Tests de idempotencia y override de ensure_guardrail (mock boto3)."""
from unittest.mock import MagicMock, patch

from src.governance.guardrails import ensure_guardrail


def test_uses_env_override_without_calling_aws():
    """Si GUARDRAIL_ID está seteado, no se crea ni se lista nada."""
    client = MagicMock()
    with patch("src.governance.guardrails._control_client", return_value=client):
        gid, ver = ensure_guardrail(guardrail_id="abc123", guardrail_version="DRAFT")
    assert gid == "abc123"
    assert ver == "DRAFT"
    client.list_guardrails.assert_not_called()
    client.create_guardrail.assert_not_called()


def test_returns_existing_when_name_matches():
    """Si el guardrail ya existe por nombre, lo devuelve sin crear."""
    client = MagicMock()
    client.list_guardrails.return_value = {
        "guardrails": [{"name": "poc-governance-guardrail", "id": "existing-id", "version": "1"}]
    }
    with patch("src.governance.guardrails._control_client", return_value=client):
        gid, ver = ensure_guardrail(name="poc-governance-guardrail")
    assert gid == "existing-id"
    assert ver == "1"
    client.create_guardrail.assert_not_called()


def test_creates_when_absent():
    """Si no existe, lo crea y devuelve el id/version nuevos."""
    client = MagicMock()
    client.list_guardrails.return_value = {"guardrails": []}
    client.create_guardrail.return_value = {"guardrailId": "new-id", "version": "DRAFT"}
    with patch("src.governance.guardrails._control_client", return_value=client):
        gid, ver = ensure_guardrail(name="poc-governance-guardrail")
    assert gid == "new-id"
    assert ver == "DRAFT"
    client.create_guardrail.assert_called_once()
    kwargs = client.create_guardrail.call_args.kwargs
    assert "contentPolicyConfig" in kwargs
    assert "topicPolicyConfig" in kwargs
    assert "sensitiveInformationPolicyConfig" in kwargs
    assert "contextualGroundingPolicyConfig" in kwargs
