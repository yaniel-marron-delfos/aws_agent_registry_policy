# Diseño — Cuarto pilar: Gobernanza de contenido con Bedrock Guardrails

**Fecha:** 2026-06-15
**Estado:** Aprobado (pendiente de revisión del spec)
**Autor:** Yaniel Marron

## Objetivo

Añadir un cuarto pilar de gobernanza al PoC: **gobernanza de contenido** mediante
Amazon Bedrock Guardrails, integrado como middleware de LangChain en el grafo del agente.

Distinción frente a los pilares existentes:

| Mecanismo | Pregunta que responde | Gobierna | Naturaleza |
|---|---|---|---|
| AgentCore Policy (Cedar) | ¿Este agente puede ejecutar esta acción? | tool calls | determinista |
| **Bedrock Guardrails** (nuevo) | ¿Este contenido es seguro? | texto in/out del LLM | probabilística |

Ambos son complementarios: Policy gobierna **acciones**, Guardrails gobierna **expresión**.

## Decisiones tomadas

1. **Integración vía middleware de LangChain** (`AgentMiddleware`), no vía el kwarg
   `guardrails` de `ChatBedrockConverse`. Da visibilidad explícita en el grafo para la demo.
2. **Migración a LangChain 1.x**: `create_react_agent` (`langgraph.prebuilt`) →
   `create_agent` (`langchain.agents`). El entorno ya tiene langchain 1.3.6 /
   langgraph 1.2.4 / langchain-aws 1.5.1 instalados; la migración es solo de código.
3. **Un único Bedrock Guardrail** cubre los 4 componentes (content filters, denied
   topics, PII, contextual grounding) vía la API `apply_guardrail`. No se usa el
   `PIIMiddleware` local de LangChain.
4. **Creación programática e idempotente** del guardrail (patrón `register_agent`).
5. **Ante intervención del guardrail**: el middleware salta a `end` con un mensaje en
   español explicando qué se bloqueó (coherente con el patrón de Policy). El PII se
   redacta (`ANONYMIZE`) y la ejecución continúa.
6. **Ante fallo de AWS** (`apply_guardrail` lanza excepción / falta permiso IAM):
   **fail-open** — log warning visible y se deja pasar. Es un PoC, no un control de
   seguridad productivo; la demo no debe romperse por un hipo de red.
7. **Tema denegado de ejemplo**: "consejos financieros".

## Verificaciones técnicas realizadas

- `apply_guardrail` disponible en cliente `bedrock-runtime` ✓
- `create_guardrail` / `list_guardrails` disponibles en cliente `bedrock` (control plane) ✓
- `langchain.agents.create_agent` importa ✓
- `langchain.agents.middleware.AgentMiddleware` expone hooks `before_model` /
  `after_model` con firma `(self, state, runtime) -> dict | None` ✓
- `JumpTo` disponible en `langchain.agents.middleware.types` para saltar a `end` ✓
- `langgraph-checkpoint-aws 1.0.7` (AgentCoreMemorySaver) ya convive con langchain 1.3.6 ✓

## Arquitectura

```
Usuario
  → before_model  → apply_guardrail(source=INPUT)  ──┬─ INTERVENED+bloquea → JumpTo end (mensaje ES)
                                                     ├─ INTERVENED+PII → redacta contenido → continúa
                                                     └─ NONE → continúa
  → LLM (Bedrock, vía create_agent)
  → after_model   → apply_guardrail(source=OUTPUT) ──┬─ INTERVENED+bloquea → JumpTo end (mensaje ES)
                                                     └─ NONE → continúa
  → tools → AgentCore Policy (Cedar)   [pilar existente]
  → respuesta

  checkpointer = AgentCoreMemorySaver   [pilar existente]
```

## Componentes

### Nuevos

**`src/governance/guardrails.py`** — gestión del guardrail (plano de control `bedrock`):
- `ensure_guardrail() -> tuple[str, str]` — idempotente. Busca por nombre con
  `list_guardrails`; si no existe, `create_guardrail` con los 4 componentes; devuelve
  `(guardrail_id, guardrail_version)`. Si `GUARDRAIL_ID` está en el entorno, lo usa
  directamente sin crear.
- Definiciones legibles de los componentes del guardrail (categorías y fuerzas) como
  constantes del módulo, en el espíritu de `policies.py`.
- `print_guardrail_summary(...)` — resumen para la consola de la demo.

**`src/middleware/guardrail_middleware.py`** — `BedrockGuardrailMiddleware(AgentMiddleware)`:
- `__init__(self, guardrail_id, guardrail_version, region, fail_open=True)`
- `before_model(state, runtime)`: extrae el último `HumanMessage`, llama
  `_apply(text, source="INPUT")`. Si interviene y bloquea → devuelve
  `{"messages": [AIMessage(mensaje_es)], "jump_to": "end"}`. Si redacta PII →
  devuelve los mensajes con el contenido redactado. Si nada → `None`.
- `after_model(state, runtime)`: extrae el último `AIMessage`, llama
  `_apply(text, source="OUTPUT")`. Mismo manejo de bloqueo. (Grounding se evalúa aquí
  cuando hay fuente disponible.)
- `_apply(self, text, source) -> GuardrailResult`: invoca
  `bedrock-runtime.apply_guardrail`; encapsula el manejo fail-open.
- El hook que puede saltar usa `@hook_config(can_jump_to=["end"])`.
- `src/middleware/__init__.py` — nuevo paquete.

### Modificados

**`src/config.py`** — `GuardrailConfig` dataclass:
- `guardrail_name: str = "poc-governance-guardrail"`
- `guardrail_id: str | None` desde `GUARDRAIL_ID` (override opcional)
- `denied_topic: str = "consejos financieros"`
- `fail_open: bool = True`
- región heredada de `AGENTCORE.region`
- Instancia global `GUARDRAILS = GuardrailConfig(...)`.

**`src/agent.py`**:
- `from langchain.agents import create_agent` (sustituye `create_react_agent`).
- `build_agent(with_memory=True, with_guardrails=True)`.
- Construye `middleware=[BedrockGuardrailMiddleware(...)]` cuando `with_guardrails` y
  hay guardrail disponible; lista vacía si no.
- `create_agent(model=llm, tools=..., checkpointer=..., system_prompt=SYSTEM_PROMPT,
  middleware=middleware)`. Verificar nombre exacto del parámetro de prompt en
  `create_agent` (era `prompt` en `create_react_agent`) durante la implementación.
- Resto de funciones (`invoke_agent`, `get_session_history`, `_extract_tool_calls`)
  sin cambios.

**`demo.py`** — Escenario 8 "Guardrails de contenido", con sub-casos:
- **8a** input con prompt attack / contenido ofensivo → bloqueado (INPUT)
- **8b** mensaje sobre "consejos financieros" (denied topic) → bloqueado
- **8c** PII en el mensaje (email/nombre) → redactado, el agente continúa
- **8d** grounding: respuesta no fundamentada → detectada (OUTPUT)
- Se omite en `--dry-run` (requiere AWS, como escenarios 4–7).
- Añadir al parser de `--scenario` y al docstring de cabecera.

**`requirements.txt`** — reflejar versiones instaladas:
- `langchain>=1.3`, `langchain-aws>=1.5`, `langgraph>=1.2`
- resto sin cambios.

**`.claude/CLAUDE.md`** — documentar:
- el cuarto pilar en la sección de objetivo y en el diagrama de arquitectura
- variable de entorno `GUARDRAIL_ID` (opcional)
- Escenario 8 en la sección de escenarios
- nota IAM sobre permisos de guardrail

## Flujo de datos (resultado de apply_guardrail)

`apply_guardrail` devuelve `action` ∈ {`NONE`, `GUARDRAIL_INTERVENED`} más `outputs`
(texto redactado) y `assessments` (qué política intervino). El middleware mapea:
- `NONE` → continúa (`return None`)
- `GUARDRAIL_INTERVENED` con texto redactado disponible (PII) → reemplaza contenido, continúa
- `GUARDRAIL_INTERVENED` que bloquea (content filter / denied topic / grounding) →
  `jump_to: end` con mensaje en español que nombra la categoría del `assessment`

## Manejo de errores

- **Fallo de `apply_guardrail`** (excepción boto3): fail-open. Log
  `logger.warning("Guardrail no disponible (...) — fail-open, contenido permitido")`
  y `return None`.
- **Guardrail no creado / sin permisos en `ensure_guardrail`**: log warning; `build_agent`
  construye el agente sin middleware de guardrail (degradación elegante). La demo del
  escenario 8 reporta que el guardrail no está disponible.
- **IAM**: `poc-agentcore-policy` necesita `bedrock:ApplyGuardrail`,
  `bedrock:CreateGuardrail`, `bedrock:ListGuardrails`. Documentar; no se modifica IAM
  en código.

## Testing / verificación

- `python demo.py --dry-run` → escenario 8 se omite, resto funciona (sin regresión).
- `python demo.py --scenario 8` con AWS real → los 4 sub-casos se comportan según lo descrito.
- Verificar import: `python -c "from src.middleware.guardrail_middleware import BedrockGuardrailMiddleware; print('OK')"`.
- Verificar que escenarios 1–7 siguen pasando tras la migración a `create_agent`
  (regresión de la migración).

## Fuera de alcance (YAGNI)

- No se usa `PIIMiddleware` local de LangChain.
- No se crea infraestructura IAM desde código.
- No se versiona el guardrail más allá de la versión por defecto que devuelve la creación.
- No se añade guardrail al `runtime_entrypoint.py` en esta iteración (solo `agent.py` /
  `demo.py`); puede ser una iteración posterior.
```
