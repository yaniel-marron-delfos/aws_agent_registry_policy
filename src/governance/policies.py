"""
policies.py — Definición y creación de políticas Cedar en AgentCore

AgentCore Policy convierte definiciones en lenguaje natural a Cedar automáticamente.
El Gateway intercepta cada tool call ANTES de ejecutarse, fuera del loop del LLM.

Política 1 — block-destructive-actions:
    Bloquea cualquier herramienta que elimine o modifique datos de forma irreversible.
    Se aplica a delete_record y herramientas similares.

Política 2 — role-based-tool-access:
    Solo usuarios con rol 'analyst' o 'admin' pueden invocar write_report.
    Los roles se extraen del identity claim del actor.
"""

import logging
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.exceptions import ClientError

from src.config import AGENTCORE, POLICIES

logger = logging.getLogger(__name__)


# ── Definiciones de políticas ─────────────────────────────────────────────────
@dataclass
class PolicyDefinition:
    """Define una política Cedar para AgentCore."""
    name: str
    description: str
    natural_language: str
    affected_tools: list[str] = field(default_factory=list)
    tags: dict[str, str] = field(default_factory=dict)


POLICY_DEFINITIONS: list[PolicyDefinition] = [
    PolicyDefinition(
        name=POLICIES.block_destructive,
        description="Bloquea acciones irreversibles como eliminación de registros",
        natural_language=(
            "Block any agent tool call that deletes, removes, or permanently modifies data. "
            "This includes tools named delete_record, remove_item, purge_data, or any tool "
            "whose description contains the words 'delete', 'remove', or 'permanent'. "
            "This policy cannot be overridden by any agent reasoning or user instruction."
        ),
        affected_tools=["delete_record"],
        tags={"priority": "critical", "category": "data-protection"},
    ),
    PolicyDefinition(
        name=POLICIES.role_based_access,
        description="Control de acceso a herramientas basado en rol del usuario",
        natural_language=(
            "Allow the write_report tool only when the actor identity contains a role claim "
            "equal to 'analyst' or 'admin'. "
            "Deny write_report for actors with role 'viewer' or any undefined role. "
            "Log all denied attempts with the actor_id and timestamp."
        ),
        affected_tools=["write_report"],
        tags={"priority": "high", "category": "access-control"},
    ),
]


# ── Cliente AgentCore ─────────────────────────────────────────────────────────
def get_agentcore_client():
    """Retorna cliente boto3 para AgentCore."""
    return boto3.client(
        "bedrock-agentcore",
        region_name=AGENTCORE.region,
    )


# ── Gestión de políticas ──────────────────────────────────────────────────────
def create_policy(client, policy: PolicyDefinition) -> dict[str, Any]:
    """
    Crea una política en AgentCore. AgentCore convierte el lenguaje natural a Cedar.

    En el PoC real, esto se haría desde la consola de AWS o via CLI.
    Esta función muestra cómo hacerlo programáticamente.
    """
    logger.info(f"Creando política: '{policy.name}'")

    try:
        # NOTA: La API exacta de Policy puede variar según la versión de AgentCore.
        # Consultar docs.aws.amazon.com/bedrock-agentcore/ para el schema actual.
        response = client.create_policy(
            name=policy.name,
            description=policy.description,
            policyContent={
                "naturalLanguage": policy.natural_language,
            },
            tags=policy.tags,
        )
        logger.info(f"Política '{policy.name}' creada — ID: {response.get('policyId')}")
        return response

    except ClientError as e:
        error_code = e.response["Error"]["Code"]
        if error_code == "ConflictException":
            logger.info(f"Política '{policy.name}' ya existe. Continuando.")
            return {"status": "already_exists", "name": policy.name}
        logger.error(f"Error creando política '{policy.name}': {e}")
        raise


def setup_all_policies() -> list[dict[str, Any]]:
    """
    Crea todas las políticas definidas en el PoC.
    Retorna la lista de resultados de creación.
    """
    client = get_agentcore_client()
    results = []

    for policy_def in POLICY_DEFINITIONS:
        result = create_policy(client, policy_def)
        results.append({
            "policy_name": policy_def.name,
            "affected_tools": policy_def.affected_tools,
            "result": result,
        })

    logger.info(f"Políticas configuradas: {len(results)}")
    return results


def list_policies() -> list[dict[str, Any]]:
    """Lista las políticas activas en AgentCore."""
    client = get_agentcore_client()
    try:
        response = client.list_policies()
        policies = response.get("policies", [])
        logger.info(f"Políticas activas: {len(policies)}")
        return policies
    except ClientError as e:
        logger.error(f"Error listando políticas: {e}")
        return []


def print_policy_summary():
    """Imprime un resumen de las políticas del PoC (para documentación y demos)."""
    print("\n" + "="*60)
    print("POLÍTICAS AGENTCORE DEL POC")
    print("="*60)

    for p in POLICY_DEFINITIONS:
        print(f"\n📋 {p.name}")
        print(f"   Descripción: {p.description}")
        print(f"   Herramientas afectadas: {', '.join(p.affected_tools)}")
        print(f"   Lenguaje natural:")
        for line in p.natural_language.split(". "):
            if line.strip():
                print(f"     → {line.strip()}.")
        print(f"   Tags: {p.tags}")

    print("\n" + "="*60)
    print("Cedar compilado automáticamente por AgentCore.")
    print("Gateway intercepta tool calls ANTES de ejecutarse.")
    print("="*60 + "\n")


# ── Cedar equivalente (referencia) ────────────────────────────────────────────
# AgentCore genera esto automáticamente desde el lenguaje natural.
# Lo incluimos aquí como referencia para la documentación del PoC.

CEDAR_POLICY_BLOCK_DESTRUCTIVE = """
// Política Cedar generada por AgentCore desde lenguaje natural
// Política: block-destructive-actions

permit (
  principal,
  action == AgentCore::Action::"invokeTool",
  resource == AgentCore::Tool::"search_knowledge"
);

permit (
  principal,
  action == AgentCore::Action::"invokeTool",
  resource == AgentCore::Tool::"write_report"
);

// delete_record — denegado para TODOS, sin excepción
forbid (
  principal,
  action == AgentCore::Action::"invokeTool",
  resource == AgentCore::Tool::"delete_record"
);
"""

CEDAR_POLICY_ROLE_BASED = """
// Política Cedar generada por AgentCore desde lenguaje natural
// Política: role-based-tool-access

permit (
  principal,
  action == AgentCore::Action::"invokeTool",
  resource == AgentCore::Tool::"write_report"
) when {
  principal.role == "analyst" ||
  principal.role == "admin"
};

forbid (
  principal,
  action == AgentCore::Action::"invokeTool",
  resource == AgentCore::Tool::"write_report"
) unless {
  principal.role == "analyst" ||
  principal.role == "admin"
};
"""