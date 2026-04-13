# Observabilidade e Auditoria de Comandos Sensíveis

## Objetivo

Padronizar instrumentação dos comandos sensíveis do domínio canônico (M1-M5), separando:

- Evento de auditoria de negócio (`auditoria_comandos_sensiveis`);
- Log estruturado técnico (`event=domain_command_event`);
- Métrica operacional (`domain_command_events_total`).

## Resultado de comando (canônico)

- `sucesso`
- `negado_autorizacao`
- `bloqueado_estado`
- `recusado_regra`
- `falha_tecnica`
- `tentativa_excecao`

## Campos mínimos de auditoria

Tabela: `auditoria_comandos_sensiveis`

- `comando_id`
- `request_id`
- `ator_usuario_id`
- `ator_perfil`
- `dominio`
- `acao`
- `entidade`
- `entidade_id`
- `resultado`
- `codigo_resultado`
- `mensagem_resultado`
- `estado_anterior`
- `estado_novo`
- `justificativa`
- `contexto`
- `payload_anterior`
- `payload_novo`
- `canal`
- `fluxo_legado`
- `excecao`
- `ocorrido_em`

## Pontos de emissão

- `auth.action_required` / `auth.action_required_from_request`:
  - início de contexto de comando;
  - negação por autorização;
  - tentativa de exceção;
  - falha técnica não tratada;
  - sucesso quando não houver evento de negócio mais rico.
- `auth.permission_required` (somente fluxos write/sensíveis):
  - mesma lógica de negação/falha/sucesso para legado controlado.
- `service_layers.competencia_lifecycle`:
  - bloqueio por estado em `assert_competencias_mutable`;
  - recusa de regra em transições inválidas;
  - sucesso de transição de competência.
- `core.audit_utils.audit_event` e `bases.routes._audit_event`:
  - sucesso com `payload_anterior/payload_novo` para trilha de negócio.
- `core.errors`:
  - reforço de `falha_tecnica` em 500/503.

## Métricas mínimas

- `domain_command_events_total{domain,action,result,channel}`

## Correlação

- `request_id` propagado por `X-Request-ID`;
- `comando_id` gerado por contexto de comando;
- log JSON e auditoria persistente compartilham `request_id/comando_id`.
