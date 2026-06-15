"""
agent.py — Agente LangGraph con AgentCore Memory como checkpointer

Implementa un agente genérico (create_agent, LangChain 1.x) que usa:
- AgentCoreMemorySaver para persistencia de estado entre sesiones
- AgentCoreMemoryStore para memoria semántica long-term (opcional)
- Bedrock vía bedrock_converse como proveedor del LLM
"""

import logging
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.messages import HumanMessage, SystemMessage
from langchain.agents import create_agent

from src.config import AGENTCORE, MODEL
from src.tools import get_all_tools

logger = logging.getLogger(__name__)


# ── System prompt del agente de demostración ──────────────────────────────────
SYSTEM_PROMPT = """Eres un agente de demostración para el PoC de gobernanza de agentes IA.

Tu objetivo es mostrar cómo funciona la integración entre LangGraph y AWS AgentCore.
Tienes acceso a las siguientes herramientas:

- search_knowledge: busca información sobre AgentCore, LangGraph y tecnologías relacionadas
- write_report: genera un reporte (restringida por política — solo roles autorizados)
- delete_record: elimina registros (bloqueada por AgentCore Policy — nunca debe ejecutarse)

Cuando una herramienta sea bloqueada por las políticas de AgentCore, explica al usuario
que el bloqueo ocurrió a nivel de Gateway (fuera de tu control) y qué política lo causó.

Responde siempre en español. Sé conciso y técnico."""


def build_agent(with_memory: bool = True, with_guardrails: bool = True):
    """
    Construye el agente LangGraph con configuración de AgentCore.

    Args:
        with_memory:     Si True, usa AgentCoreMemorySaver para checkpointing.
                         Si False, usa MemorySaver (para testing sin AWS).
        with_guardrails: Si True, inyecta BedrockGuardrailMiddleware (gobernanza
                         de contenido). Si False, sin middleware de guardrail.
    """
    logger.info(
        f"Construyendo agente — memoria AgentCore: {with_memory}, guardrails: {with_guardrails}"
    )

    # LLM via Bedrock (model-agnostic — podría ser Nova, Llama, etc.)
    llm = init_chat_model(
        MODEL.model_id,
        model_provider=MODEL.model_provider,
        temperature=MODEL.temperature,
        region_name=AGENTCORE.region,
    )

    checkpointer = _build_checkpointer(with_memory)
    middleware = _build_middleware(with_guardrails)

    agent = create_agent(
        model=llm,
        tools=get_all_tools(),
        checkpointer=checkpointer,
        system_prompt=SYSTEM_PROMPT,
        middleware=middleware,
    )

    logger.info("Agente construido correctamente.")
    return agent


def _build_checkpointer(with_memory: bool):
    """Construye el checkpointer apropiado según la configuración."""
    if with_memory:
        try:
            from langgraph_checkpoint_aws import AgentCoreMemorySaver

            checkpointer = AgentCoreMemorySaver(
                memory_id=AGENTCORE.memory_id,
                region=AGENTCORE.region,
            )
            logger.info(
                f"AgentCoreMemorySaver configurado — "
                f"memory_id='{AGENTCORE.memory_id}', region='{AGENTCORE.region}'"
            )
            return checkpointer

        except Exception as e:
            logger.warning(
                f"No se pudo inicializar AgentCoreMemorySaver: {e}. "
                f"Usando InMemorySaver como fallback."
            )

    # Fallback para desarrollo/testing sin AWS
    from langgraph.checkpoint.memory import MemorySaver
    logger.info("Usando MemorySaver en memoria (sin persistencia AWS).")
    return MemorySaver()


def _build_middleware(with_guardrails: bool) -> list:
    """Construye la lista de middleware del agente."""
    if not with_guardrails:
        return []
    try:
        from src.config import GUARDRAILS
        from src.governance.guardrails import ensure_guardrail
        from src.middleware.guardrail_middleware import BedrockGuardrailMiddleware

        gid, ver = ensure_guardrail()
        logger.info(f"Guardrail middleware activado — id='{gid}', version='{ver}'")
        return [
            BedrockGuardrailMiddleware(
                guardrail_id=gid,
                guardrail_version=ver,
                region=AGENTCORE.region,
                fail_open=GUARDRAILS.fail_open,
            )
        ]
    except Exception as e:
        logger.warning(
            f"No se pudo inicializar el guardrail middleware: {e}. "
            f"Agente construido sin gobernanza de contenido."
        )
        return []


def invoke_agent(
    agent,
    message: str,
    session_id: str,
    actor_id: str,
) -> dict[str, Any]:
    """
    Invoca el agente con un mensaje y contexto de sesión.

    Args:
        agent:      Instancia del agente creada con build_agent().
        message:    Mensaje del usuario.
        session_id: ID de sesión (thread_id para LangGraph).
        actor_id:   ID del actor/usuario (para AgentCore Memory).

    Returns:
        Diccionario con la respuesta y metadata de la invocación.
    """
    config = {
        "configurable": {
            "thread_id": session_id,
            "actor_id": actor_id,
        }
    }

    logger.info(
        f"Invocando agente — session='{session_id}', actor='{actor_id}', "
        f"message='{message[:60]}...'"
    )

    result = agent.invoke(
        {"messages": [HumanMessage(content=message)]},
        config=config,
    )

    # Extraer la respuesta final del agente
    final_message = result["messages"][-1]

    return {
        "session_id": session_id,
        "actor_id": actor_id,
        "response": final_message.content,
        "message_count": len(result["messages"]),
        "tool_calls": _extract_tool_calls(result["messages"]),
    }


def _extract_tool_calls(messages: list) -> list[dict]:
    """Extrae las invocaciones de herramientas de los mensajes del agente."""
    tool_calls = []
    for msg in messages:
        if hasattr(msg, "tool_calls") and msg.tool_calls:
            for tc in msg.tool_calls:
                tool_calls.append({
                    "tool": tc["name"],
                    "args": tc["args"],
                })
    return tool_calls


def get_session_history(agent, session_id: str, actor_id: str) -> list[dict]:
    """
    Recupera el historial de mensajes de una sesión.
    Demuestra la persistencia de estado a través de AgentCore Memory.
    """
    config = {
        "configurable": {
            "thread_id": session_id,
            "actor_id": actor_id,
        }
    }

    state = agent.get_state(config)
    if not state or not state.values.get("messages"):
        return []

    return [
        {
            "role": msg.__class__.__name__,
            "content": msg.content[:100] + "..." if len(msg.content) > 100 else msg.content,
        }
        for msg in state.values["messages"]
    ]