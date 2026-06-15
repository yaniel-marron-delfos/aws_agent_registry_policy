"""
runtime_entrypoint.py — Entrypoint para AgentCore Runtime (serverless)

Cuando el agente se despliega via AgentCore Runtime, este archivo es el
punto de entrada. AgentCore gestiona el scaling, VPC y ciclo de vida.

Uso:
    # Despliegue local para testing
    python runtime_entrypoint.py

    # Despliegue en AgentCore Runtime (via CLI)
    agentcore deploy --entrypoint runtime_entrypoint.py
"""

import logging

from bedrock_agentcore.runtime import BedrockAgentCoreApp

from src.agent import build_agent, invoke_agent

logger = logging.getLogger(__name__)

# Inicializar la app de AgentCore
app = BedrockAgentCoreApp()

# Construir el agente una sola vez al iniciar el runtime
_agent = build_agent(with_memory=True)


@app.entrypoint
def agent_invocation(payload: dict, context) -> dict:
    """
    Entrypoint del agente para AgentCore Runtime.

    AgentCore invoca esta función por cada request, pasando:
    - payload: datos de la invocación (prompt, session_id, actor_id)
    - context: contexto de ejecución (identidad, metadata de AgentCore)

    Returns:
        Diccionario con la respuesta del agente.
    """
    prompt     = payload.get("prompt", "")
    session_id = payload.get("session_id", context.get("sessionId", "default"))
    actor_id   = payload.get("actor_id", context.get("actorId", "unknown"))

    logger.info(
        f"Request recibido — session='{session_id}', actor='{actor_id}', "
        f"prompt_len={len(prompt)}"
    )

    if not prompt:
        return {"error": "El campo 'prompt' es requerido.", "status": "error"}

    result = invoke_agent(
        agent=_agent,
        message=prompt,
        session_id=session_id,
        actor_id=actor_id,
    )

    return {
        "response": result["response"],
        "session_id": result["session_id"],
        "tool_calls": result["tool_calls"],
        "status": "success",
    }


if __name__ == "__main__":
    # Ejecución local (fuera de AgentCore Runtime)
    logging.basicConfig(level=logging.INFO)
    logger.info("Iniciando agente en modo local (sin AgentCore Runtime)...")
    app.run()