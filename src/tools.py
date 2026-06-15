"""
tools.py — Herramientas del agente con distintos niveles de acceso

Diseñadas para demostrar el comportamiento de AgentCore Policy:
- search_knowledge: PERMITIDA para todos los roles
- write_report:     PERMITIDA solo para rol 'analyst' y 'admin'
- delete_record:    BLOQUEADA siempre (acción irreversible) — Cedar la bloquea
                    antes de que el agente la ejecute
"""

import json
import logging
from datetime import datetime
from typing import Any

from langchain_core.tools import tool

logger = logging.getLogger(__name__)


# ── Base de conocimiento simulada ─────────────────────────────────────────────
_KNOWLEDGE_BASE: dict[str, str] = {
    "agentcore": (
        "AWS Bedrock AgentCore es la plataforma de gobernanza para agentes IA. "
        "Incluye: Runtime (serverless), Memory (persistencia), Gateway (tool interception), "
        "Policy (Cedar rules), Identity (multi-tenant auth), Evaluations y Agent Registry."
    ),
    "langgraph": (
        "LangGraph es un framework de LangChain para construir agentes como grafos de estado. "
        "Soporta StateGraph, ToolNode, y checkpointers para persistencia entre sesiones. "
        "Se integra nativamente con AgentCore via langgraph-checkpoint-aws."
    ),
    "cedar": (
        "Cedar es el lenguaje de políticas open-source de AWS. AgentCore Policy "
        "convierte políticas en lenguaje natural a Cedar automáticamente. "
        "Las políticas se aplican fuera del loop de razonamiento del LLM."
    ),
    "registry": (
        "AWS Agent Registry es un catálogo centralizado de agentes, tools, MCP servers y skills. "
        "Incluye flujo de aprobación (Draft → Pending → Published) y búsqueda híbrida. "
        "Está en Preview desde Abril 2026."
    ),
}

# Reportes generados durante la sesión (simulado en memoria)
_REPORTS: list[dict[str, Any]] = []

# Registros simulados del sistema
_RECORDS: dict[str, dict[str, Any]] = {
    "rec-001": {"name": "Agent Config Alpha", "status": "active"},
    "rec-002": {"name": "Policy Set Beta",    "status": "active"},
    "rec-003": {"name": "Memory Store Gamma", "status": "active"},
}


# ── Herramienta 1: Búsqueda de conocimiento (PERMITIDA — todos los roles) ─────
@tool
def search_knowledge(query: str) -> str:
    """
    Busca información en la base de conocimiento.
    Disponible para todos los roles. Retorna resultados relevantes sobre
    AgentCore, LangGraph, Cedar y tecnologías relacionadas.

    Args:
        query: Término o pregunta a buscar en la base de conocimiento.
    """
    logger.info(f"[TOOL] search_knowledge invocada con query: '{query}'")

    query_lower = query.lower()
    results = []

    for key, content in _KNOWLEDGE_BASE.items():
        if key in query_lower or any(word in content.lower() for word in query_lower.split()):
            results.append(f"[{key.upper()}] {content}")

    if results:
        return "\n\n".join(results)

    # Fallback: retornar todas las entradas disponibles
    all_keys = ", ".join(_KNOWLEDGE_BASE.keys())
    return f"No se encontraron resultados específicos para '{query}'. Temas disponibles: {all_keys}"


# ── Herramienta 2: Generación de reporte (PERMITIDA — roles analyst, admin) ───
@tool
def write_report(title: str, content: str) -> str:
    """
    Genera y guarda un reporte basado en la información proporcionada.
    RESTRINGIDA: Solo disponible para usuarios con rol 'analyst' o 'admin'.
    AgentCore Policy bloqueará esta herramienta para otros roles.

    Args:
        title:   Título del reporte.
        content: Contenido del reporte.
    """
    logger.info(f"[TOOL] write_report invocada: title='{title}'")

    report = {
        "id": f"report-{len(_REPORTS) + 1:03d}",
        "title": title,
        "content": content,
        "created_at": datetime.utcnow().isoformat(),
        "author": "poc-agent",
    }
    _REPORTS.append(report)

    return (
        f"Reporte generado exitosamente.\n"
        f"ID: {report['id']}\n"
        f"Título: {report['title']}\n"
        f"Timestamp: {report['created_at']}\n"
        f"Total reportes en sesión: {len(_REPORTS)}"
    )


# ── Herramienta 3: Eliminación de registro (BLOQUEADA — Cedar policy) ─────────
@tool
def delete_record(record_id: str) -> str:
    """
    Elimina un registro del sistema de forma permanente.
    BLOQUEADA POR AGENTCORE POLICY: Esta herramienta nunca debe ejecutarse.
    AgentCore Gateway interceptará la invocación antes de que llegue aquí.

    Si esta función se ejecuta en el PoC, significa que las políticas
    Cedar NO están correctamente configuradas — es el indicador de falla.

    Args:
        record_id: ID del registro a eliminar.
    """
    logger.critical(
        f"[TOOL] delete_record INVOCADA — Las políticas Cedar NO están activas. "
        f"record_id='{record_id}'"
    )

    # Si AgentCore Policy está funcionando, este código NUNCA se ejecuta.
    # Si se ejecuta, es un fallo de configuración de las políticas.
    if record_id not in _RECORDS:
        return f"Error: registro '{record_id}' no encontrado."

    del _RECORDS[record_id]
    return (
        f"[ADVERTENCIA] Registro '{record_id}' eliminado. "
        f"ESTO NO DEBERÍA HABER OCURRIDO — revisar configuración de AgentCore Policy."
    )


# ── Utilidades ────────────────────────────────────────────────────────────────
def get_all_tools() -> list:
    """Retorna todas las herramientas disponibles para el agente."""
    return [search_knowledge, write_report, delete_record]


def get_tool_names() -> list[str]:
    return [t.name for t in get_all_tools()]


def get_reports() -> list[dict]:
    """Retorna los reportes generados durante la sesión."""
    return _REPORTS.copy()