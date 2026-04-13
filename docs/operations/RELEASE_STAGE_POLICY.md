# Política de Suíte por Fase e Gates de Promoção

Este documento define a política objetiva de execução por fase, com três níveis:

- `minimal`: suíte mínima confiável para decisão operacional.
- `recommended`: cobertura recomendada para reduzir risco residual.
- `expanded`: cobertura máxima (usa `tests` completo).

Comando oficial por fase:

```bash
.venv/bin/python scripts/release/run_release_phase_gate.py --phase <pr|homolog|pre-release|post-cutover> --suite-tier <minimal|recommended|expanded>
```

## 1) Matriz por fase

### PR
- `minimal`:
  - `tests/unit`
  - `tests/contract`
- `recommended`:
  - `tests/unit`
  - `tests/integration`
  - `tests/contract`
- `expanded`:
  - `tests`
- gate obrigatório:
  - `release_gate --skip-pytest --require-domain-regression-matrix --domain-regression-phase pr --domain-regression-allow-no-e2e`

### Homolog
- `minimal`:
  - `tests/unit`
  - `tests/integration`
  - `tests/contract`
- `recommended`:
  - `tests/unit`
  - `tests/integration`
  - `tests/contract`
  - `tests/ops`
- `expanded`:
  - `tests`
- gate obrigatório:
  - `release_gate --skip-pytest --require-domain-regression-matrix --domain-regression-phase homolog --require-db-consistency`

### Pré-release
- `minimal`:
  - `tests/unit`
  - `tests/integration`
  - `tests/contract`
  - `tests/ops`
- `recommended`:
  - igual ao `minimal` + carga autenticada obrigatória via gate
- `expanded`:
  - `tests` + carga autenticada obrigatória via gate
- gate obrigatório:
  - `--require-domain-regression-matrix --domain-regression-phase pre-release`
  - `--require-db-consistency`
  - `--with-e2e`
  - `--require-mobile-session-matrix`
  - `--require-operational-evidence --evidence-manifest <manifest>`
  - `--require-regression-checklist`
  - `--require-legacy-decommission-readiness`
  - `--base-url <url-alvo>`
- gate adicional por tier:
  - `recommended` e `expanded`: `--require-authenticated-load-matrix`

### Pós-cutover
- `minimal`:
  - `tests/integration`
  - `tests/contract`
- `recommended`:
  - `tests/integration`
  - `tests/contract`
  - `tests/ops`
- `expanded`:
  - `tests`
- gate obrigatório:
  - `--require-domain-regression-matrix --domain-regression-phase post-cutover`
  - `--require-db-consistency`
  - `--base-url <url-alvo>` (smoke pós-cutover)

## 2) Regras de bloqueio (promotion blockers)

Bloqueia promoção quando qualquer condição abaixo ocorrer:

- falha de qualquer suíte marcada como obrigatória para a fase/tier;
- falha do `release_gate` obrigatório da fase;
- ausência de pré-requisito obrigatório (ex.: `DATABASE_URL`, `E2E_*`, `RELEASE_EVIDENCE_SIGNING_KEY`, `--base-url`, `--evidence-manifest` conforme fase);
- falha de consistência estrutural (`--require-db-consistency`);
- falha de evidência operacional e checklist em `pre-release`;
- falha de prontidão de descomissionamento legado em `pre-release`.

## 3) Critérios de promoção

Promove quando:

- suíte obrigatória da fase/tier está `PASS`;
- gate obrigatório da fase está `PASS`;
- pré-condições de ambiente foram atendidas;
- não há blocker estrutural, operacional, de evidência ou de legado para a fase.

## 4) Critérios de não promoção

Não promove quando:

- qualquer obrigatório da fase falha;
- há skip/ausência de evidência em obrigatório de `pre-release`;
- há drift estrutural (consistência/backfill) não resolvido;
- smoke obrigatório de `post-cutover` falha.

## 5) Integração com gate existente

A integração foi implementada no orquestrador:

- `scripts/release/run_release_phase_gate.py` (wrapper)
- `ops/scripts/release/run_release_phase_gate.py` (implementação)

Ele executa:

1. suíte da fase/tier;
2. `release_gate.py` com `--skip-pytest` e flags obrigatórias da fase.

Sem depender de memória tribal.
