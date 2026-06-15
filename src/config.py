"""
config.py — Configuración centralizada del PoC AgentCore + LangGraph
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Cargar variables de entorno desde .env antes de leer cualquier configuración
load_dotenv()


@dataclass
class AgentCoreConfig:
    """Configuración de AWS Bedrock AgentCore."""
    region: str = "us-east-1"
    memory_id: str = "poc-governance-memory"
    agent_name: str = "poc-governance-agent"
    agent_description: str = "Agente de demostración — gobernanza con AgentCore (LangGraph PoC)"
    registry_name: str = "poc-governance-registry"


@dataclass
class ModelConfig:
    """Configuración del modelo de lenguaje."""
    # claude-3-5-sonnet llegó a EOL en Bedrock — usar inference profile de Claude Sonnet 4
    model_id: str = os.getenv("BEDROCK_MODEL_ID", "us.anthropic.claude-sonnet-4-20250514-v1:0")
    model_provider: str = "bedrock_converse"
    temperature: float = 0.0


@dataclass
class PoliciesConfig:
    """Nombres de las políticas Cedar a crear en AgentCore."""
    block_destructive: str = "block-destructive-actions"
    role_based_access: str = "role-based-tool-access"


@dataclass
class GuardrailConfig:
    """Configuración del Bedrock Guardrail (gobernanza de contenido)."""
    guardrail_name: str = "poc-governance-guardrail"
    # Override opcional: si está, se usa este guardrail en vez de crear uno
    guardrail_id: str | None = None
    denied_topic: str = "consejos financieros"
    # fail_open=True → ante error de AWS se permite el contenido (PoC, no producción)
    fail_open: bool = True


@dataclass
class LangSmithConfig:
    """Configuración de LangSmith para observabilidad (opcional)."""
    enabled: bool = bool(os.getenv("LANGSMITH_API_KEY"))
    project: str = "poc-agentcore-langgraph"
    tracing_v2: bool = True


# Configuraciones globales del PoC
AGENTCORE = AgentCoreConfig(
    region=os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
    memory_id=os.getenv("AGENTCORE_MEMORY_ID", "poc-governance-memory"),
    agent_name=os.getenv("AGENT_NAME", "poc-governance-agent"),
    registry_name=os.getenv("AGENT_REGISTRY_NAME", "poc-governance-registry"),
)

MODEL = ModelConfig()
POLICIES = PoliciesConfig()
GUARDRAILS = GuardrailConfig(
    guardrail_id=os.getenv("GUARDRAIL_ID"),
)
LANGSMITH = LangSmithConfig()

# Roles de usuario disponibles para demostrar control por rol
USER_ROLES = {
    "analyst": ["search_knowledge", "write_report"],      # acceso completo
    "viewer":  ["search_knowledge"],                       # solo lectura
    "admin":   ["search_knowledge", "write_report"],       # igual que analyst
}

# Configurar LangSmith si está disponible
if LANGSMITH.enabled:
    os.environ["LANGCHAIN_TRACING_V2"] = "true"
    os.environ["LANGCHAIN_PROJECT"] = LANGSMITH.project