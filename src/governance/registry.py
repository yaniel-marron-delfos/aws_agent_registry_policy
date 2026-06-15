"""
registry.py — Registro del agente PoC en AWS Agent Registry

AWS Agent Registry (Preview) organiza los agentes en dos niveles:

  Registry (catálogo)
    └── Registry Record (el agente, con metadata + descriptor)

Ciclo de vida de un record:
  CREATING → DRAFT → PENDING_APPROVAL → APPROVED | REJECTED → DEPRECATED

Operaciones implementadas (cliente bedrock-agentcore-control, plano de control):
  - ensure_registry()              crea el Registry del PoC si no existe
  - agent_exists()                 verifica si un agente ya está registrado (por nombre)
  - register_agent()               registra el agente (DRAFT) y lo envía a aprobación
  - submit_for_approval()          DRAFT → PENDING_APPROVAL
  - approve_agent()                PENDING_APPROVAL → APPROVED (acción de administrador)
  - get_agent_record()             recupera un record por su ID
  - list_registered_agents()       lista los records del Registry

MCP servers (mismo ciclo de vida y aprobación que los agentes):
  - register_mcp_server()          registra un MCP server (descriptorType=MCP)
  - list_mcp_servers()             lista solo los records de tipo MCP
  - discover_mcp_servers()         descubrimiento por capacidad (búsqueda híbrida)

Agent skills (capacidades reutilizables, formato SKILL.md):
  - register_skill()               registra una skill (descriptorType=AGENT_SKILLS)
  - list_skills()                  lista solo los records de tipo AGENT_SKILLS
  - discover_skills()              descubrimiento por capacidad (búsqueda híbrida)

Agentes A2A (interoperabilidad agent-to-agent, formato Agent Card):
  - register_a2a_agent()           registra un Agent Card A2A (descriptorType=A2A)
  - list_a2a_agents()              lista solo los records de tipo A2A
  - discover_a2a_agents()          descubrimiento por capacidad (búsqueda híbrida)

Búsqueda (cliente bedrock-agentcore, plano de datos):
  - search_agents()                búsqueda híbrida sobre uno o varios Registries
"""

import json
import logging
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError

from src.config import AGENTCORE

logger = logging.getLogger(__name__)


# ── Metadata del agente (descriptor CUSTOM del record) ───────────────────────
AGENT_METADATA = {
    "name": AGENTCORE.agent_name,
    "description": AGENTCORE.agent_description,
    "version": "1.0.0",
    "framework": "langgraph",
    "model": "us.anthropic.claude-sonnet-4-20250514-v1:0",
    "owner": "ai-platform-team",
    "capabilities": [
        "knowledge-search",
        "report-generation",
    ],
    "tools": [
        {
            "name": "search_knowledge",
            "description": "Búsqueda en base de conocimiento — disponible para todos los roles",
            "access": "public",
        },
        {
            "name": "write_report",
            "description": "Generación de reportes — restringida a roles analyst/admin",
            "access": "restricted",
        },
        {
            "name": "delete_record",
            "description": "Eliminación de registros — bloqueada por policy Cedar",
            "access": "blocked",
        },
    ],
    "policies": [
        "block-destructive-actions",
        "role-based-tool-access",
    ],
    "infrastructure": {
        "runtime": "agentcore-serverless",
        "memory": "agentcore-memory",
        "region": AGENTCORE.region,
    },
    "poc": True,
}


# ── Clientes ──────────────────────────────────────────────────────────────────
def get_control_client():
    """Plano de control: gestión de Registries y Records."""
    return boto3.client("bedrock-agentcore-control", region_name=AGENTCORE.region)


def get_data_client():
    """Plano de datos: búsqueda de records publicados."""
    return boto3.client("bedrock-agentcore", region_name=AGENTCORE.region)


# ── Registry (catálogo contenedor) ────────────────────────────────────────────
def find_registry(name: str) -> dict[str, Any] | None:
    """Busca un Registry por nombre. Retorna su summary o None si no existe."""
    client = get_control_client()
    next_token = None
    while True:
        kwargs = {"maxResults": 50}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_registries(**kwargs)
        for reg in response.get("registries", []):
            if reg["name"] == name:
                return reg
        next_token = response.get("nextToken")
        if not next_token:
            return None


def ensure_registry(name: str | None = None, auto_approval: bool = False) -> str:
    """
    Garantiza que el Registry del PoC existe y retorna su registryId.

    Args:
        name:          Nombre del Registry (default: el configurado en config.py).
        auto_approval: Si True, los records se aprueban automáticamente al enviarse.
                       False reproduce el flujo organizacional con aprobador humano.
    """
    name = name or AGENTCORE.registry_name
    existing = find_registry(name)
    if existing:
        logger.info(f"Registry '{name}' ya existe — ID: {existing['registryId']}")
        return existing["registryId"]

    client = get_control_client()
    logger.info(f"Creando Registry '{name}' (autoApproval={auto_approval})...")
    client.create_registry(
        name=name,
        description="Catálogo de agentes del PoC de gobernanza (LangGraph + AgentCore)",
        approvalConfiguration={"autoApproval": auto_approval},
    )

    # Esperar a que el Registry esté operativo
    for _ in range(30):
        reg = find_registry(name)
        if reg and reg.get("status") not in ("CREATING", None):
            logger.info(f"Registry '{name}' — status: {reg['status']}, ID: {reg['registryId']}")
            return reg["registryId"]
        time.sleep(2)

    raise TimeoutError(f"El Registry '{name}' no llegó a estado operativo.")


# ── Verificación de existencia ────────────────────────────────────────────────
def agent_exists(registry_id: str, name: str | None = None) -> dict[str, Any] | None:
    """
    Verifica si un agente ya está registrado en el Registry (búsqueda por nombre).

    Returns:
        El summary del record si existe (con recordId, status, etc.), o None.
    """
    name = name or AGENTCORE.agent_name
    client = get_control_client()
    response = client.list_registry_records(
        registryId=registry_id,
        name=name,
        maxResults=10,
    )
    records = response.get("registryRecords", []) or response.get("records", [])
    for record in records:
        if record.get("name") == name:
            logger.info(
                f"Agente '{name}' ya registrado — recordId: {record.get('recordId')}, "
                f"status: {record.get('status')}"
            )
            return record

    logger.info(f"Agente '{name}' no encontrado en el Registry {registry_id}.")
    return None


# ── Registro y flujo de aprobación ────────────────────────────────────────────
def register_agent(endpoint_url: str | None = None) -> dict[str, Any]:
    """
    Registra el agente del PoC en AWS Agent Registry y lo envía a aprobación.

    Flujo completo:
      1. Garantiza que el Registry del PoC existe (lo crea si hace falta).
      2. Verifica si el agente ya está registrado (idempotente).
      3. Crea el record con descriptor CUSTOM (metadata JSON del agente) → DRAFT.
      4. Lo envía a aprobación → PENDING_APPROVAL.

    Args:
        endpoint_url: URL del agente desplegado en AgentCore Runtime (opcional).

    Returns:
        Diccionario con registry_id, record_id, status y siguiente paso.
    """
    registry_id = ensure_registry()

    # Idempotencia: si ya existe, retornar el record existente
    existing = agent_exists(registry_id)
    if existing:
        return {
            "registry_id": registry_id,
            "record_id": existing.get("recordId"),
            "status": existing.get("status"),
            "name": AGENTCORE.agent_name,
            "already_registered": True,
            "next_step": _next_step_for(existing.get("status", "")),
        }

    metadata = dict(AGENT_METADATA)
    if endpoint_url:
        metadata["endpoint"] = endpoint_url

    client = get_control_client()
    logger.info(f"Registrando agente '{AGENTCORE.agent_name}' en Registry {registry_id}...")

    response = client.create_registry_record(
        registryId=registry_id,
        name=AGENTCORE.agent_name,
        description=AGENTCORE.agent_description,
        descriptorType="CUSTOM",
        descriptors={
            "custom": {"inlineContent": json.dumps(metadata, ensure_ascii=False)},
        },
    )
    record_id = response["recordId"] if "recordId" in response else response.get("recordArn", "").split("/")[-1]

    # Esperar a que salga de CREATING antes de enviarlo a aprobación
    status = _wait_for_record(client, registry_id, record_id, leave=("CREATING",))
    logger.info(f"Record creado — ID: {record_id}, status: {status}")

    if status == "DRAFT":
        status = submit_for_approval(registry_id, record_id)

    return {
        "registry_id": registry_id,
        "record_id": record_id,
        "status": status,
        "name": AGENTCORE.agent_name,
        "already_registered": False,
        "next_step": _next_step_for(status),
    }


def submit_for_approval(registry_id: str, record_id: str) -> str:
    """Envía un record DRAFT a aprobación (DRAFT → PENDING_APPROVAL)."""
    client = get_control_client()
    logger.info(f"Enviando record {record_id} a aprobación...")
    client.submit_registry_record_for_approval(
        registryId=registry_id,
        recordId=record_id,
    )
    record = get_agent_record(registry_id, record_id)
    status = record.get("status", "PENDING_APPROVAL")
    logger.info(f"Record {record_id} — status: {status}")
    return status


def approve_agent(registry_id: str, record_id: str, reason: str = "Aprobado para el PoC") -> str:
    """
    Aprueba un record pendiente (PENDING_APPROVAL → APPROVED).
    En una organización real esto lo haría un administrador desde la consola.
    """
    client = get_control_client()
    client.update_registry_record_status(
        registryId=registry_id,
        recordId=record_id,
        status="APPROVED",
        statusReason=reason,
    )
    record = get_agent_record(registry_id, record_id)
    status = record.get("status", "APPROVED")
    logger.info(f"Record {record_id} aprobado — status: {status}")
    return status


# ── Recuperación ──────────────────────────────────────────────────────────────
def get_agent_record(registry_id: str, record_id: str) -> dict[str, Any]:
    """
    Recupera un record por su ID. Incluye la metadata (descriptor) parseada
    en la clave 'agent_metadata' si el descriptor es CUSTOM.
    """
    client = get_control_client()
    try:
        record = client.get_registry_record(
            registryId=registry_id,
            recordId=record_id,
        )
    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceNotFoundException":
            logger.warning(f"Record {record_id} no encontrado en Registry {registry_id}.")
            return {}
        raise

    descriptors = record.get("descriptors", {})
    inline = descriptors.get("custom", {}).get("inlineContent")
    if inline:
        try:
            record["agent_metadata"] = json.loads(inline)
        except json.JSONDecodeError:
            record["agent_metadata"] = None

    mcp = descriptors.get("mcp", {})
    for source_key, target_key in (("server", "mcp_server"), ("tools", "mcp_tools")):
        inline = mcp.get(source_key, {}).get("inlineContent")
        if inline:
            try:
                parsed = json.loads(inline)
            except json.JSONDecodeError:
                parsed = None
            # El descriptor de tools es el resultado de tools/list: {"tools": [...]}
            if target_key == "mcp_tools" and isinstance(parsed, dict):
                parsed = parsed.get("tools", parsed)
            record[target_key] = parsed

    skill_md = descriptors.get("agentSkills", {}).get("skillMd", {}).get("inlineContent")
    if skill_md:
        record["skill_md"] = skill_md
        record["skill_frontmatter"] = _parse_skill_frontmatter(skill_md)

    card = descriptors.get("a2a", {}).get("agentCard", {}).get("inlineContent")
    if card:
        try:
            record["a2a_agent_card"] = json.loads(card)
        except json.JSONDecodeError:
            record["a2a_agent_card"] = None
    return record


def _parse_skill_frontmatter(skill_md: str) -> dict[str, str]:
    """Extrae los campos del frontmatter YAML de un SKILL.md (parser mínimo key: value)."""
    text = skill_md.lstrip()
    if not text.startswith("---"):
        return {}
    end = text.find("---", 3)
    if end == -1:
        return {}
    fields: dict[str, str] = {}
    for line in text[3:end].strip().splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            fields[key.strip()] = value.strip()
    return fields


def list_registered_agents(registry_id: str) -> list[dict[str, Any]]:
    """Lista todos los records del Registry (con paginación)."""
    client = get_control_client()
    records: list[dict[str, Any]] = []
    next_token = None
    while True:
        kwargs = {"registryId": registry_id, "maxResults": 50}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_registry_records(**kwargs)
        records.extend(response.get("registryRecords", []) or response.get("records", []))
        next_token = response.get("nextToken")
        if not next_token:
            break
    logger.info(f"Records en el Registry {registry_id}: {len(records)}")
    return records


def search_agents(query: str, registry_ids: list[str]) -> list[dict[str, Any]]:
    """
    Búsqueda híbrida (semántica + keyword) sobre uno o varios Registries.
    Es la operación que otros agentes/equipos usarían para descubrir este agente.
    Opera en el plano de datos (bedrock-agentcore).
    """
    client = get_data_client()
    try:
        response = client.search_registry_records(
            searchQuery=query,
            registryIds=registry_ids,
            maxResults=10,
        )
        results = response.get("registryRecords", []) or response.get("records", [])
        logger.info(f"Búsqueda '{query}' — {len(results)} resultados.")
        return results
    except ClientError as e:
        logger.error(f"Error en búsqueda del Registry: {e}")
        return []


# ── MCP servers en el Registry ────────────────────────────────────────────────
# Versiones de esquema que acepta la API (validadas empíricamente contra AWS):
# el descriptor del server sigue el server.json oficial del MCP Registry, y el
# de tools el formato del resultado tools/list del protocolo MCP.
MCP_SERVER_SCHEMA_VERSION = "2025-09-29"
MCP_TOOLS_PROTOCOL_VERSION = "2025-06-18"


def register_mcp_server(
    name: str,
    description: str,
    server_config: dict[str, Any],
    tools: list[dict[str, Any]],
    auto_submit: bool = True,
) -> dict[str, Any]:
    """
    Registra un MCP server en el Registry (descriptorType=MCP).

    El Registry cataloga el server y su lista de tools por separado, de modo
    que la búsqueda híbrida puede encontrarlo por capacidad ("un server que
    haga X"), no solo por nombre. Sigue el mismo ciclo de aprobación que los
    agentes: DRAFT → PENDING_APPROVAL → APPROVED.

    Formatos que valida la API (descubiertos empíricamente):
      - server: documento server.json oficial del MCP Registry
        (schemaVersion "2025-09-29" — requiere name reverse-DNS, description,
        version y remotes/packages)
      - tools: resultado de tools/list del protocolo MCP, es decir
        {"tools": [{"name", "description", "inputSchema"}, ...]}
        (protocolVersion "2025-06-18")

    Args:
        name:          Nombre del record en el catálogo.
        description:   Descripción para búsqueda y revisión del aprobador.
        server_config: Documento server.json del MCP server (name reverse-DNS,
                       description, version, remotes con type y url).
        tools:         Lista de tools que expone, formato MCP
                       [{"name", "description", "inputSchema"}, ...].
        auto_submit:   Si True, lo envía a aprobación tras crearlo.

    Returns:
        Diccionario con registry_id, record_id, status y siguiente paso.
    """
    registry_id = ensure_registry()

    # Idempotencia: si ya existe un record con ese nombre, retornarlo
    existing = agent_exists(registry_id, name=name)
    if existing:
        return {
            "registry_id": registry_id,
            "record_id": existing.get("recordId"),
            "status": existing.get("status"),
            "name": name,
            "already_registered": True,
            "next_step": _next_step_for(existing.get("status", "")),
        }

    client = get_control_client()
    logger.info(f"Registrando MCP server '{name}' en Registry {registry_id}...")

    response = client.create_registry_record(
        registryId=registry_id,
        name=name,
        description=description,
        descriptorType="MCP",
        descriptors={
            "mcp": {
                "server": {
                    "schemaVersion": MCP_SERVER_SCHEMA_VERSION,
                    "inlineContent": json.dumps(server_config, ensure_ascii=False),
                },
                "tools": {
                    "protocolVersion": MCP_TOOLS_PROTOCOL_VERSION,
                    "inlineContent": json.dumps({"tools": tools}, ensure_ascii=False),
                },
            },
        },
    )
    record_id = response.get("recordId") or response.get("recordArn", "").split("/")[-1]

    status = _wait_for_record(client, registry_id, record_id, leave=("CREATING",))
    logger.info(f"MCP server registrado — ID: {record_id}, status: {status}")

    if auto_submit and status == "DRAFT":
        status = submit_for_approval(registry_id, record_id)

    return {
        "registry_id": registry_id,
        "record_id": record_id,
        "status": status,
        "name": name,
        "already_registered": False,
        "next_step": _next_step_for(status),
    }


def list_mcp_servers(registry_id: str) -> list[dict[str, Any]]:
    """Lista solo los MCP servers del Registry (filtro descriptorType=MCP)."""
    client = get_control_client()
    servers: list[dict[str, Any]] = []
    next_token = None
    while True:
        kwargs = {"registryId": registry_id, "descriptorType": "MCP", "maxResults": 50}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_registry_records(**kwargs)
        servers.extend(response.get("registryRecords", []) or response.get("records", []))
        next_token = response.get("nextToken")
        if not next_token:
            break
    logger.info(f"MCP servers en el Registry {registry_id}: {len(servers)}")
    return servers


def discover_mcp_servers(query: str, registry_ids: list[str]) -> list[dict[str, Any]]:
    """
    Descubre MCP servers por capacidad usando búsqueda híbrida.
    Filtra los resultados al tipo MCP (la búsqueda devuelve todos los tipos).
    """
    hits = search_agents(query, registry_ids)
    mcp_hits = [h for h in hits if h.get("descriptorType") == "MCP"]
    logger.info(f"Descubrimiento MCP '{query}' — {len(mcp_hits)} de {len(hits)} resultados.")
    return mcp_hits


# ── Agent skills en el Registry ───────────────────────────────────────────────
def register_skill(
    name: str,
    skill_md: str,
    auto_submit: bool = True,
) -> dict[str, Any]:
    """
    Registra una agent skill en el Registry (descriptorType=AGENT_SKILLS).

    Una skill es una capacidad reutilizable descrita en formato SKILL.md: un
    documento markdown que DEBE empezar con frontmatter YAML (delimitado por
    '---') con al menos 'name' y 'description'. Es el mismo formato de las
    skills de Claude Code. Sigue el ciclo DRAFT → PENDING_APPROVAL → APPROVED.

    Args:
        name:       Nombre del record en el catálogo.
        skill_md:   Contenido del SKILL.md. Debe empezar con frontmatter YAML
                    (--- ... ---) con 'name' y 'description'.
        auto_submit: Si True, lo envía a aprobación tras crearlo.

    Returns:
        Diccionario con registry_id, record_id, status y siguiente paso.
    """
    if not skill_md.lstrip().startswith("---"):
        raise ValueError(
            "skill_md debe empezar con frontmatter YAML delimitado por '---' "
            "(con al menos 'name' y 'description')."
        )

    registry_id = ensure_registry()

    existing = agent_exists(registry_id, name=name)
    if existing:
        return {
            "registry_id": registry_id,
            "record_id": existing.get("recordId"),
            "status": existing.get("status"),
            "name": name,
            "already_registered": True,
            "next_step": _next_step_for(existing.get("status", "")),
        }

    client = get_control_client()
    logger.info(f"Registrando skill '{name}' en Registry {registry_id}...")

    response = client.create_registry_record(
        registryId=registry_id,
        name=name,
        descriptorType="AGENT_SKILLS",
        descriptors={
            "agentSkills": {
                "skillMd": {"inlineContent": skill_md},
            },
        },
    )
    record_id = response.get("recordId") or response.get("recordArn", "").split("/")[-1]

    status = _wait_for_record(client, registry_id, record_id, leave=("CREATING",))
    logger.info(f"Skill registrada — ID: {record_id}, status: {status}")

    if auto_submit and status == "DRAFT":
        status = submit_for_approval(registry_id, record_id)

    return {
        "registry_id": registry_id,
        "record_id": record_id,
        "status": status,
        "name": name,
        "already_registered": False,
        "next_step": _next_step_for(status),
    }


def list_skills(registry_id: str) -> list[dict[str, Any]]:
    """Lista solo las agent skills del Registry (filtro descriptorType=AGENT_SKILLS)."""
    client = get_control_client()
    skills: list[dict[str, Any]] = []
    next_token = None
    while True:
        kwargs = {"registryId": registry_id, "descriptorType": "AGENT_SKILLS", "maxResults": 50}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_registry_records(**kwargs)
        skills.extend(response.get("registryRecords", []) or response.get("records", []))
        next_token = response.get("nextToken")
        if not next_token:
            break
    logger.info(f"Agent skills en el Registry {registry_id}: {len(skills)}")
    return skills


def discover_skills(query: str, registry_ids: list[str]) -> list[dict[str, Any]]:
    """
    Descubre agent skills por capacidad usando búsqueda híbrida.
    Filtra los resultados al tipo AGENT_SKILLS.
    """
    hits = search_agents(query, registry_ids)
    skill_hits = [h for h in hits if h.get("descriptorType") == "AGENT_SKILLS"]
    logger.info(f"Descubrimiento de skills '{query}' — {len(skill_hits)} de {len(hits)} resultados.")
    return skill_hits


# ── Agentes A2A en el Registry ────────────────────────────────────────────────
# Versión del esquema de Agent Card que acepta la API (validada empíricamente):
# sigue el spec del protocolo A2A (agent-to-agent).
A2A_AGENT_CARD_SCHEMA_VERSION = "0.3.0"


def register_a2a_agent(
    name: str,
    agent_card: dict[str, Any],
    auto_submit: bool = True,
) -> dict[str, Any]:
    """
    Registra un Agent Card A2A en el Registry (descriptorType=A2A).

    El protocolo A2A (agent-to-agent) describe un agente mediante un "Agent
    Card": un documento JSON con su endpoint, transporte, capacidades y skills,
    de modo que otros agentes puedan interoperar con él de forma estándar.

    Campos requeridos por el esquema 0.3.0 (validado contra la API):
    protocolVersion, name, description, url, preferredTransport, version,
    capabilities, defaultInputModes, defaultOutputModes, skills.
    Sigue el ciclo DRAFT → PENDING_APPROVAL → APPROVED.

    Args:
        name:        Nombre del record en el catálogo.
        agent_card:  Documento Agent Card A2A (dict, ver campos arriba).
        auto_submit: Si True, lo envía a aprobación tras crearlo.

    Returns:
        Diccionario con registry_id, record_id, status y siguiente paso.
    """
    registry_id = ensure_registry()

    existing = agent_exists(registry_id, name=name)
    if existing:
        return {
            "registry_id": registry_id,
            "record_id": existing.get("recordId"),
            "status": existing.get("status"),
            "name": name,
            "already_registered": True,
            "next_step": _next_step_for(existing.get("status", "")),
        }

    client = get_control_client()
    logger.info(f"Registrando agente A2A '{name}' en Registry {registry_id}...")

    response = client.create_registry_record(
        registryId=registry_id,
        name=name,
        descriptorType="A2A",
        descriptors={
            "a2a": {
                "agentCard": {
                    "schemaVersion": A2A_AGENT_CARD_SCHEMA_VERSION,
                    "inlineContent": json.dumps(agent_card, ensure_ascii=False),
                },
            },
        },
    )
    record_id = response.get("recordId") or response.get("recordArn", "").split("/")[-1]

    status = _wait_for_record(client, registry_id, record_id, leave=("CREATING",))
    logger.info(f"Agente A2A registrado — ID: {record_id}, status: {status}")

    if auto_submit and status == "DRAFT":
        status = submit_for_approval(registry_id, record_id)

    return {
        "registry_id": registry_id,
        "record_id": record_id,
        "status": status,
        "name": name,
        "already_registered": False,
        "next_step": _next_step_for(status),
    }


def list_a2a_agents(registry_id: str) -> list[dict[str, Any]]:
    """Lista solo los agentes A2A del Registry (filtro descriptorType=A2A)."""
    client = get_control_client()
    agents: list[dict[str, Any]] = []
    next_token = None
    while True:
        kwargs = {"registryId": registry_id, "descriptorType": "A2A", "maxResults": 50}
        if next_token:
            kwargs["nextToken"] = next_token
        response = client.list_registry_records(**kwargs)
        agents.extend(response.get("registryRecords", []) or response.get("records", []))
        next_token = response.get("nextToken")
        if not next_token:
            break
    logger.info(f"Agentes A2A en el Registry {registry_id}: {len(agents)}")
    return agents


def discover_a2a_agents(query: str, registry_ids: list[str]) -> list[dict[str, Any]]:
    """
    Descubre agentes A2A por capacidad usando búsqueda híbrida.
    Filtra los resultados al tipo A2A.
    """
    hits = search_agents(query, registry_ids)
    a2a_hits = [h for h in hits if h.get("descriptorType") == "A2A"]
    logger.info(f"Descubrimiento A2A '{query}' — {len(a2a_hits)} de {len(hits)} resultados.")
    return a2a_hits


# ── Utilidades ────────────────────────────────────────────────────────────────
def _wait_for_record(client, registry_id: str, record_id: str, leave: tuple, timeout: int = 60) -> str:
    """Espera a que el record salga de los estados transitorios indicados."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = client.get_registry_record(registryId=registry_id, recordId=record_id)
        status = record.get("status", "")
        if status not in leave:
            return status
        time.sleep(2)
    return status


def _next_step_for(status: str) -> str:
    return {
        "DRAFT": "Enviar a aprobación con submit_for_approval().",
        "PENDING_APPROVAL": "Un administrador debe aprobarlo (approve_agent() o consola AWS).",
        "APPROVED": "El agente ya es descubrible en el catálogo organizacional.",
        "REJECTED": "Revisar statusReason, corregir la metadata y volver a registrar.",
        "CREATE_FAILED": "Revisar statusReason del record y reintentar el registro.",
    }.get(status, "Consultar el estado del record en la consola AWS.")


def print_registration_summary(registration_result: dict[str, Any]):
    """Imprime un resumen del registro del agente."""
    print("\n" + "=" * 60)
    print("REGISTRO EN AWS AGENT REGISTRY")
    print("=" * 60)
    print(f"\n✅ Agente: {registration_result.get('name')}")
    print(f"   Registry ID: {registration_result.get('registry_id', 'N/A')}")
    print(f"   Record ID:   {registration_result.get('record_id', 'N/A')}")
    print(f"   Status:      {registration_result.get('status', 'N/A')}")
    if registration_result.get("already_registered"):
        print("   (El agente ya estaba registrado — operación idempotente.)")
    print(f"\n📋 Flujo de aprobación:")
    print(f"   DRAFT → [submit] → PENDING_APPROVAL → [admin aprueba] → APPROVED")
    print(f"\n🔍 Una vez APPROVED, el agente es descubrible via:")
    print(f"   - AWS Console (Agent Registry)")
    print(f"   - API: search_agents('governance agent', [registry_id])")
    print(f"   - MCP server: desde IDEs como VS Code o Cursor")
    print(f"\n📌 {registration_result.get('next_step', '')}")
    print("=" * 60 + "\n")
