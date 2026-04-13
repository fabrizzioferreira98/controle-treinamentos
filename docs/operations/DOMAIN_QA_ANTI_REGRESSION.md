# QA e Anti-Regressão por Domínio (M1-M6 + Estrutural)

Este documento define a estratégia de qualidade orientada a risco para proteger rollout, backfill, cutover e desligamento progressivo de legado.

## 1) Princípios

- cobertura orientada a risco, não a percentual;
- estado, autorização e exceção são obrigatórios em cenários críticos;
- rollout estrutural (schema/backfill/reconciliação) faz parte da suite, não trilha separada;
- legado só pode ser desligado com evidência de uso zero por janela observável.

## 2) Matriz de risco por domínio

- M1 Pessoas Operacionais
  - risco crítico: drift de identidade por writer paralelo ou projeção Piloto indevida.
  - proteção: lifecycle completo + bloqueio por competência + projeção unidirecional.
- M2 Treinamento/Habilitação
  - risco crítico: divergência semântica segmentado vs clássico e validade histórica.
  - proteção: origem_modelo explícita, periodicidade unificada, evidência por estado.
- M3 Missão/Pernoite
  - risco crítico: contagem dupla e ambiguidade auto/manual.
  - proteção: origem/estado/preferência manual > auto + justificativa em exceção.
- M4 Produtividade/Competência
  - risco crítico: mutação em competência fechada/revisão.
  - proteção: lifecycle + guards + conferência separada do motor.
- M5 Governança/Autorização
  - risco crítico: bypass de comando por permissão de leitura ou canal.
  - proteção: RBAC+contexto+estado com ações canônicas.
- Estrutural/Cutover
  - risco crítico: migração incompleta, backfill inconsistente, constraint prematuro.
  - proteção: consistency checker + backfill idempotente + gate de release.
- Legado Transitório
  - risco crítico: writer legado reativar comportamento antigo.
  - proteção: compatibilidade controlada + medição de uso + corte progressivo.

## 3) Suite mínima por fase

- PR
  - unit/integration/contract de alto risco por domínio.
  - checks estruturais em dry-run quando DATABASE_URL estiver disponível.
- Homologação
  - unit+integration+contract+ops completos.
  - `run_db_consistency` obrigatório.
  - `run_domain_backfill` dry-run obrigatório.
  - smoke HML opcional controlado.
- Pré-release
  - suite completa não-e2e.
  - e2e crítico de sessão/canal/autorização.
  - consistência e backfill dry-run obrigatórios.
- Pós-cutover
  - sanity de contratos/integrações canônicas.
  - consistência e backfill dry-run obrigatórios.
  - smoke HTTP do alvo quando aplicável.

## 4) Execução automatizada

- script de matriz:
  - `python scripts/qa/run_domain_regression_matrix.py --phase pr --json`
  - `python scripts/qa/run_domain_regression_matrix.py --phase homolog --json`
  - `python scripts/qa/run_domain_regression_matrix.py --phase pre-release --json`
  - `python scripts/qa/run_domain_regression_matrix.py --phase post-cutover --base-url <url> --json`
- integração no gate:
  - `--require-domain-regression-matrix --domain-regression-phase pre-release`.

## 5) Critério de pronto para desligamento de legado

- zero writes legados em janela mínima acordada;
- equivalência mínima comprovada por contratos e reconciliação;
- zero pendências em `run_domain_backfill.py --json`;
- zero inconsistências em `run_db_consistency.py --json`.
