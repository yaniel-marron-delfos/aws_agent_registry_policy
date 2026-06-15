"""
guardrail_middleware.py — BedrockGuardrailMiddleware

Middleware de LangChain (AgentMiddleware) que aplica un Bedrock Guardrail al
texto de entrada (before_model) y de salida (after_model) del agente, vía la
API apply_guardrail. Gobierna CONTENIDO, complementando a AgentCore Policy
(que gobierna ACCIONES).
"""

import logging
from dataclasses import dataclass

import boto3
from langchain_core.messages import AIMessage, HumanMessage
from langchain.agents.middleware import AgentMiddleware, hook_config

logger = logging.getLogger(__name__)

_SOURCE_INPUT = "INPUT"
_SOURCE_OUTPUT = "OUTPUT"


@dataclass
class GuardrailResult:
    """Resultado normalizado de una evaluación de guardrail."""
    blocked: bool
    reason: str = ""
    redacted_text: str | None = None


class BedrockGuardrailMiddleware(AgentMiddleware):
    """Aplica un Bedrock Guardrail en los límites del modelo."""

    def __init__(
        self,
        guardrail_id: str,
        guardrail_version: str,
        region: str,
        fail_open: bool = True,
    ):
        super().__init__()
        self.guardrail_id = guardrail_id
        self.guardrail_version = guardrail_version
        self.region = region
        self.fail_open = fail_open
        self._client = boto3.client("bedrock-runtime", region_name=region)

    def _apply(self, text: str, source: str) -> GuardrailResult:
        """Llama apply_guardrail y normaliza la respuesta. Maneja fail-open/closed."""
        try:
            resp = self._client.apply_guardrail(
                guardrailIdentifier=self.guardrail_id,
                guardrailVersion=self.guardrail_version,
                source=source,
                content=[{"text": {"text": text, "qualifiers": ["guard_content"]}}],
            )
        except Exception as e:
            if self.fail_open:
                logger.warning(
                    f"Guardrail no disponible ({e}) — fail-open, contenido permitido."
                )
                return GuardrailResult(blocked=False)
            logger.error(f"Guardrail no disponible ({e}) — fail-closed, contenido bloqueado.")
            return GuardrailResult(blocked=True, reason=f"guardrail no disponible: {e}")

        if resp.get("action") != "GUARDRAIL_INTERVENED":
            return GuardrailResult(blocked=False)

        # Intervino: ¿hay texto redactado (PII)? → no bloquea, sustituye
        outputs = resp.get("outputs") or []
        redacted = outputs[0]["text"] if outputs and "text" in outputs[0] else None
        if redacted is not None and redacted != text:
            return GuardrailResult(blocked=False, redacted_text=redacted)

        # Si no hay redacción, es un bloqueo (content filter / denied topic / grounding)
        reason = _summarize_assessments(resp.get("assessments") or [])
        return GuardrailResult(blocked=True, reason=reason)

    @hook_config(can_jump_to=["end"])
    def before_model(self, state, runtime):
        """Valida el último mensaje humano antes de invocar al modelo."""
        msgs = state.get("messages") or []
        last_human = next(
            (m for m in reversed(msgs) if isinstance(m, HumanMessage)), None
        )
        if last_human is None or not isinstance(last_human.content, str):
            return None
        return self._guard_message(last_human, source=_SOURCE_INPUT, phase="entrada")

    @hook_config(can_jump_to=["end"])
    def after_model(self, state, runtime):
        """Valida el último mensaje del modelo antes de continuar."""
        msgs = state.get("messages") or []
        last_ai = next((m for m in reversed(msgs) if isinstance(m, AIMessage)), None)
        if last_ai is None or not isinstance(last_ai.content, str) or not last_ai.content:
            return None
        return self._guard_message(last_ai, source=_SOURCE_OUTPUT, phase="salida")

    def _guard_message(self, message: "AIMessage | HumanMessage", source: str, phase: str):
        """Aplica el guardrail a un mensaje y traduce el resultado a estado del grafo."""
        result = self._apply(message.content, source=source)

        if result.blocked:
            aviso = (
                f"Bloqueado por Bedrock Guardrails ({phase}): {result.reason}. "
                f"Este control actúa sobre el CONTENIDO, fuera del razonamiento del LLM."
            )
            return {"messages": [AIMessage(content=aviso)], "jump_to": "end"}

        if result.redacted_text is not None:
            # Copia inmutable con el mismo id → el reducer add_messages la reemplaza
            redacted = message.model_copy(update={"content": result.redacted_text})
            return {"messages": [redacted]}

        return None


def _summarize_assessments(assessments: list) -> str:
    """Construye un texto legible de qué política del guardrail intervino."""
    parts = []
    for a in assessments:
        if "topicPolicy" in a:
            topics = [t.get("name", "?") for t in a["topicPolicy"].get("topics", [])]
            parts.append(f"tema denegado ({', '.join(topics)})")
        if "contentPolicy" in a:
            cats = [f.get("type", "?") for f in a["contentPolicy"].get("filters", [])]
            parts.append(f"filtro de contenido ({', '.join(cats)})")
        if "sensitiveInformationPolicy" in a:
            types = [p.get("type", "?") for p in a["sensitiveInformationPolicy"].get("piiEntities", [])]
            parts.append(f"PII detectada ({', '.join(types)})")
        if "contextualGroundingPolicy" in a:
            parts.append("grounding/relevancia insuficiente")
    return "; ".join(parts) or "política de contenido"
