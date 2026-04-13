# Programa de Descomissionamento Seguro do Legado

## Objetivo

Retirar superfícies legadas de circulação sem regressão operacional, com telemetria, cutover progressivo, fallback temporário e remoção final rastreável.

## Controles operacionais

- `LEGACY_FLOW_WRITE_MODE`:
  - `enabled`: legado ainda aceita write (fase inicial controlada).
  - `observe`: legado aceita write, com foco em medição para corte.
  - `read_only`: legado bloqueia mutações e mantém leitura.
  - `disabled`: legado indisponível (sunset completo da superfície).
- `AUTHZ_ENFORCE_ROLE_MATRIX=1` recomendado para fase final de corte.

## Ready check obrigatório

- Script: `python scripts/release/run_legacy_decommission_readiness.py --json`
- Critérios base:
  - `legacy_writes_window <= limite` (ideal: `0`);
  - `training_classic_create_window <= limite` (ideal: `0`);
  - `role_required` residual fora de `auth.py` = `0`;
  - sem expansão de `legacy_flow=True` fora da allowlist transitória;
  - sem expansão de `frontend_compat_enabled()` fora da allowlist transitória;
  - sem expansão de `treinamentos_legacy:write` fora de adapters autorizados.
- Endurecimento pré-corte:
  - adicionar `--require-read-only-mode`.

## Fases recomendadas

1. **Freeze de expansão**
   - bloquear novas superfícies `legacy_flow=True` fora da allowlist.
   - impedir novos writes clássicos sem trilha.
2. **Observação**
   - manter `LEGACY_FLOW_WRITE_MODE=observe`.
   - medir uso real por `auditoria_comandos_sensiveis`.
3. **Read-only**
   - ativar `LEGACY_FLOW_WRITE_MODE=read_only`.
   - validar zero writes legados por janela observável.
4. **Cutover**
   - validar release gate + readiness + consistency checker.
   - manter fallback lógico temporário com kill switch.
5. **Remoção**
   - remover adapters/rotas/flags só após janela estável sem uso.
   - atualizar runbooks e evidências de corte.

## Inventário atual do legado remanescente (baseline)

- **M1 Pessoas**
  - `backend/src/controle_treinamentos/blueprints/cadastros/routes.py`: redirects compat no `GET` (tripulantes list/form).
  - `backend/src/controle_treinamentos/blueprints/bases/routes.py`: suporte transitório `origem_vinculo=autonomo_migracao`.
- **M2 Treinamento**
  - Writers legados ainda ativos e explicitamente marcados (`legacy_flow=True`) em:
    - `backend/src/controle_treinamentos/blueprints/cadastros/routes_treinamentos.py`
    - `backend/src/controle_treinamentos/api/http/cadastros/routes.py`
  - Permissão transitória: `treinamentos_legacy:write`.
- **M3 Operações**
  - Fluxo unificado com semântica de origem/estado/precedência no domínio; não adicionar novos caminhos paralelos.
- **M4 Produtividade**
  - Conferência canônica via action decorator.
  - Superfícies SSR remanescentes devem convergir para handlers canônicos antes da remoção final.
- **M5 Governança**
  - `role_required` residual permitido apenas em `auth.py` como bridge transitório.
  - `endpoint_permission_map` apenas como fallback transitório até migração completa para decorators canônicos.
- **Transversal**
  - Superfícies de redirect compat permitidas apenas na allowlist fixa do readiness check.

## Fallback temporário

- Fallback permitido somente com prazo e dono.
- Reativação temporária deve ser auditada e registrada em release evidence.
- Não promover adapter transitório a writer oficial.
