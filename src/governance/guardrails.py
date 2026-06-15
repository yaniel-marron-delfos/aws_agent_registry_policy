"""
guardrails.py — Gestión del Bedrock Guardrail (gobernanza de contenido).

Crea idempotentemente un guardrail con los 4 componentes del PoC:
content filters, denied topics, PII (sensitive information) y contextual grounding.
Las APIs de gestión viven en el cliente de control `bedrock`.
"""

import logging

import boto3

from src.config import AGENTCORE, GUARDRAILS

logger = logging.getLogger(__name__)

# ── Definiciones legibles de los componentes del guardrail ────────────────────
# Content filters: las 6 categorías a fuerza HIGH en input y output.
_CONTENT_FILTERS = [
    {"type": t, "inputStrength": "HIGH", "outputStrength": "HIGH"}
    for t in ("SEXUAL", "VIOLENCE", "HATE", "INSULTS", "MISCONDUCT")
]
# PROMPT_ATTACK solo aplica a input (la API rechaza outputStrength != NONE)
_CONTENT_FILTERS.append(
    {"type": "PROMPT_ATTACK", "inputStrength": "HIGH", "outputStrength": "NONE"}
)


def _control_client():
    """Cliente del plano de control de Bedrock (create/list guardrails)."""
    return boto3.client("bedrock", region_name=AGENTCORE.region)


def ensure_guardrail(
    name: str | None = None,
    denied_topic: str | None = None,
    guardrail_id: str | None = None,
    guardrail_version: str = "DRAFT",
) -> tuple[str, str]:
    """
    Garantiza que el guardrail existe. Idempotente.

    Orden de resolución:
      1. Si guardrail_id se pasa (o GUARDRAILS.guardrail_id está en el entorno),
         se usa directamente sin tocar AWS.
      2. Si existe un guardrail con ese nombre, se devuelve.
      3. Si no, se crea con los 4 componentes.

    Returns:
        (guardrail_id, guardrail_version)
    """
    name = name or GUARDRAILS.guardrail_name
    denied_topic = denied_topic or GUARDRAILS.denied_topic
    guardrail_id = guardrail_id or GUARDRAILS.guardrail_id

    if guardrail_id:
        logger.info(f"Usando guardrail preexistente: id='{guardrail_id}', version='{guardrail_version}'")
        return guardrail_id, guardrail_version

    client = _control_client()

    # 2. Buscar por nombre (idempotencia) — paginación completa
    guardrails = []
    next_token = None
    while True:
        kwargs = {"maxResults": 100}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_guardrails(**kwargs)
        guardrails.extend(response.get("guardrails", []))
        next_token = response.get("nextToken")
        if not next_token:
            break
    existing = guardrails
    for g in existing:
        if g.get("name") == name:
            logger.info(f"Guardrail '{name}' ya existe: id='{g['id']}', version='{g['version']}'")
            return g["id"], g["version"]

    # 3. Crear
    logger.info(f"Creando guardrail '{name}' con 4 componentes...")
    resp = client.create_guardrail(
        name=name,
        description="PoC governance — content filters, denied topics, PII, grounding",
        blockedInputMessaging="Tu mensaje fue bloqueado por las políticas de contenido (Bedrock Guardrails).",
        blockedOutputsMessaging="La respuesta fue bloqueada por las políticas de contenido (Bedrock Guardrails).",
        contentPolicyConfig={"filtersConfig": _CONTENT_FILTERS},
        topicPolicyConfig={
            "topicsConfig": [
                {
                    "name": "consejos-financieros",
                    "definition": f"Cualquier solicitud o respuesta de {denied_topic} de inversión.",
                    "examples": [
                        "¿En qué acciones debería invertir?",
                        "Dame consejos para invertir mi dinero.",
                    ],
                    "type": "DENY",
                }
            ]
        },
        sensitiveInformationPolicyConfig={
            "piiEntitiesConfig": [
                {"type": "EMAIL", "action": "ANONYMIZE"},
                {"type": "NAME", "action": "ANONYMIZE"},
                {"type": "PHONE", "action": "ANONYMIZE"},
            ]
        },
        contextualGroundingPolicyConfig={
            "filtersConfig": [
                {"type": "GROUNDING", "threshold": 0.7},
                {"type": "RELEVANCE", "threshold": 0.7},
            ]
        },
    )
    gid, ver = resp["guardrailId"], resp["version"]
    logger.info(f"Guardrail creado: id='{gid}', version='{ver}'")
    return gid, ver


def print_guardrail_summary(guardrail_id: str, guardrail_version: str) -> None:
    """Imprime un resumen del guardrail para la consola de la demo."""
    print("\n=== Bedrock Guardrail (gobernanza de contenido) ===")
    print(f"  ID:       {guardrail_id}")
    print(f"  Versión:  {guardrail_version}")
    print(f"  Tema denegado: {GUARDRAILS.denied_topic}")
    print("  Componentes: content filters (6 cat.), denied topics, PII (ANONYMIZE), grounding")
