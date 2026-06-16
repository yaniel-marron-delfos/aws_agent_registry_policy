# PoC — Gobernanza de Agentes IA con AWS AgentCore + LangGraph

<p align="center">
  <img src="architecture.png" alt="Arquitectura del PoC" width="100%">
</p>

Proof of Concept que demuestra la integración entre **LangGraph/LangChain** y **AWS Bedrock AgentCore**, enfocado en gobernanza de agentes:

1. **AgentCore Policy (Cedar)** — intercepta tool calls antes de ejecutarse, fuera del loop del LLM
2. **AgentCore Memory** — persistencia de estado entre sesiones sin infraestructura custom
3. **AWS Agent Registry** — catálogo centralizado con flujo de aprobación (`DRAFT → PENDING_APPROVAL → APPROVED`)
4. **Bedrock Guardrails** — gobernanza de contenido (filtros, temas denegados, PII, grounding) como middleware de LangChain antes y después del LLM

## Estructura del proyecto

```
aws-agentcore-langchain/
├── .env                      ← variables de entorno (NO commitear)
├── .gitignore
├── README.md
├── requirements.txt
├── demo.py                   ← entrypoint: 8 escenarios de demostración autocontenidos
├── runtime_entrypoint.py     ← entrypoint para AgentCore Runtime (serverless deploy)
└── src/                      ← código fuente del agente
    ├── config.py             ← configuración centralizada, carga .env
    ├── agent.py              ← agente create_agent con AgentCoreMemorySaver + guardrail middleware
    ├── tools.py              ← 3 herramientas con distintos niveles de permiso
    ├── governance/           ← pilares de gobernanza (Policy + Registry + Guardrails)
    │   ├── policies.py       ← políticas Cedar + Cedar compilado de referencia
    │   ├── registry.py       ← registro y aprobación en AWS Agent Registry
    │   └── guardrails.py     ← creación idempotente del Bedrock Guardrail (4 componentes)
    └── middleware/           ← middleware de LangChain
        └── guardrail_middleware.py ← BedrockGuardrailMiddleware (before/after_model)
```

## Requisitos

- Python 3.12
- Cuenta AWS con acceso a Bedrock AgentCore (región `us-east-1`)
- Memory Store creado en AgentCore (ID en `AGENTCORE_MEMORY_ID`)

## Instalación

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Configuración

Crear `.env` en la raíz del proyecto:

```
AWS_DEFAULT_REGION=us-east-1
AWS_ACCESS_KEY_ID=<credencial IAM>
AWS_SECRET_ACCESS_KEY=<credencial IAM>
AGENTCORE_MEMORY_ID=<id del Memory Store, formato nombre-XXXXXXXXXX>
AGENT_NAME=poc-governance-agent
AGENT_REGISTRY_NAME=poc-governance-registry   # opcional
GUARDRAIL_ID=<opcional>                       # si está, usa ese guardrail en vez de crear uno
BEDROCK_MODEL_ID=<opcional, override del modelo>
LANGSMITH_API_KEY=<opcional>
LANGCHAIN_TRACING_V2=false                    # true solo si hay API key de LangSmith
LANGCHAIN_PROJECT=poc-agentcore-langgraph
```

El modelo por defecto es `us.anthropic.claude-sonnet-4-20250514-v1:0` (Claude Sonnet 4 via
inference profile — el Claude 3.5 Sonnet original del PoC llegó a fin de vida en Bedrock).

## Uso

```bash
# Demo sin AWS (MemorySaver local)
python demo.py --dry-run

# Solo escenario 1 (Policy bloquea delete_record)
python demo.py --scenario 1

# Todos los escenarios con AgentCore real
python demo.py
```

## AWS Agent Registry

El Registry organiza los agentes en dos niveles: un **Registry** (catálogo) que contiene
**Records** (los agentes registrados). El ciclo de vida real de un record es:

```
CREATING → DRAFT → PENDING_APPROVAL → APPROVED | REJECTED → DEPRECATED
```

Operaciones disponibles en `src/governance/registry.py`:

```python
from src.governance.registry import (
    ensure_registry,      # crea el Registry del PoC si no existe
    agent_exists,         # verifica si el agente ya está registrado (por nombre)
    register_agent,       # flujo completo idempotente: DRAFT → PENDING_APPROVAL
    approve_agent,        # PENDING_APPROVAL → APPROVED (acción de administrador)
    get_agent_record,     # recupera un record con su metadata parseada
    search_agents,        # búsqueda híbrida (semántica + keyword)
)

# Registrar y enviar a aprobación
result = register_agent()                          # → status: PENDING_APPROVAL

# Aprobar (como administrador)
approve_agent(result["registry_id"], result["record_id"])

# Verificar existencia / recuperar / buscar
agent_exists(result["registry_id"])                # → summary del record o None
get_agent_record(result["registry_id"], result["record_id"])
search_agents("governance agent", [result["registry_id"]])
```

Las APIs de gestión usan el cliente `bedrock-agentcore-control`; la búsqueda usa
`bedrock-agentcore` (plano de datos) y tarda ~1 minuto en indexar records nuevos.

### MCP servers en el Registry

Los MCP servers se catalogan con el mismo flujo de aprobación que los agentes,
usando `descriptorType="MCP"`. El Registry valida los formatos: el server debe ser
un **server.json oficial del MCP Registry** (schemaVersion `2025-09-29`) y las tools
el **resultado de `tools/list`** del protocolo MCP (protocolVersion `2025-06-18`).

```python
from src.governance.registry import (
    register_mcp_server,   # registra y envía a aprobación (DRAFT → PENDING_APPROVAL)
    list_mcp_servers,      # lista solo los records de tipo MCP
    discover_mcp_servers,  # descubrimiento por capacidad (búsqueda híbrida)
)

result = register_mcp_server(
    name="poc-knowledge-mcp-server",
    description="MCP server del PoC",
    server_config={                      # server.json (name reverse-DNS, ≤100 chars de description)
        "name": "com.delfoslabs.poc/knowledge-server",
        "description": "Base de conocimiento de gobernanza como tools MCP.",
        "version": "1.0.0",
        "remotes": [{"type": "streamable-http", "url": "https://mcp.poc.internal/knowledge"}],
    },
    tools=[{"name": "search_knowledge", "description": "...", "inputSchema": {...}}],
)

discover_mcp_servers("knowledge base search", [result["registry_id"]])
```

### Agent skills en el Registry

Las agent skills se catalogan con `descriptorType="AGENT_SKILLS"`. El contenido es un
**SKILL.md** que debe empezar con frontmatter YAML (`---` con `name` y `description`),
el mismo formato de las skills de Claude Code.

```python
from src.governance.registry import register_skill, list_skills, discover_skills

SKILL_MD = """---
name: cedar-governance
description: Genera y valida políticas Cedar para AgentCore desde lenguaje natural.
---

# Cedar Governance Skill
Convierte requisitos de gobernanza en políticas Cedar para AgentCore Policy.
"""

result = register_skill(name="poc-cedar-governance-skill", skill_md=SKILL_MD)
discover_skills("Cedar policy governance", [result["registry_id"]])
```

### Agentes A2A en el Registry

Los agentes A2A (agent-to-agent) se catalogan con `descriptorType="A2A"`. El contenido
es un **Agent Card del protocolo A2A** (schemaVersion `0.3.0`) que describe el endpoint,
transporte, capacidades y skills del agente para interoperar de forma estándar.

```python
from src.governance.registry import register_a2a_agent, list_a2a_agents, discover_a2a_agents

AGENT_CARD = {
    "protocolVersion": "0.3.0",
    "name": "poc-governance-a2a-agent",
    "description": "Agente de gobernanza interoperable via A2A.",
    "url": "https://a2a.poc.internal/governance",
    "preferredTransport": "JSONRPC",
    "version": "1.0.0",
    "capabilities": {"streaming": False, "pushNotifications": False},
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain"],
    "skills": [{"id": "search_knowledge", "name": "Knowledge Search",
                "description": "Busca en la base de conocimiento.", "tags": ["knowledge"]}],
}

result = register_a2a_agent(name="poc-governance-a2a-agent", agent_card=AGENT_CARD)
discover_a2a_agents("interoperable governance agent", [result["registry_id"]])
```

El Registry soporta **4 tipos de descriptor**, todos cubiertos por el PoC:
`CUSTOM` (esc. 4), `MCP` (esc. 5), `AGENT_SKILLS` (esc. 6) y `A2A` (esc. 7).

## Escenarios de demostración

| # | Escenario | Validación |
|---|---|---|
| 1 | Policy bloquea acción destructiva (`delete_record`) | El tool call nunca se ejecuta; Cedar lo intercepta |
| 2 | Control por rol (`write_report`) | `viewer` → DENY, `analyst` → ALLOW; auditado en CloudTrail |
| 3 | Persistencia de estado | Segunda invocación con el mismo `session_id` recuerda el contexto |
| 4 | Registro y descubrimiento en Agent Registry | El agente queda `APPROVED` en el catálogo y la búsqueda híbrida lo encuentra sin conocer su ID (requiere AWS — se omite en `--dry-run`) |
| 5 | MCP servers en el Registry | Un MCP server queda catalogado con sus tools (descriptorType `MCP`) y es descubrible por capacidad, p. ej. "knowledge base search" (requiere AWS — se omite en `--dry-run`) |
| 6 | Agent skills en el Registry | Una agent skill (SKILL.md, descriptorType `AGENT_SKILLS`) queda catalogada y es descubrible por capacidad, p. ej. "Cedar policy" (requiere AWS — se omite en `--dry-run`) |
| 7 | Agentes A2A en el Registry | Un Agent Card del protocolo A2A (descriptorType `A2A`) queda catalogado y es descubrible por capacidad, p. ej. "interoperable agent" (requiere AWS — se omite en `--dry-run`) |
| 8 | Gobernanza de contenido (Bedrock Guardrails) | El guardrail (4 componentes) actúa como middleware: 8a prompt attack bloqueado, 8b tema denegado ("consejos financieros") bloqueado, 8c PII redactada y continúa, 8d grounding detecta una alucinación (requiere AWS — se omite en `--dry-run`) |

Detalle del Escenario 8 y su relación con AgentCore Policy: ver [`docs/escenario-8-guardrails-y-policy.md`](docs/escenario-8-guardrails-y-policy.md).

Ver `.claude/CLAUDE.md` para la documentación completa de arquitectura, políticas y errores conocidos.
