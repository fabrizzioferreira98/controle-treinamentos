# Domain Schema + Backfill Rollout (M1-M5)

Este runbook formaliza a evolução estrutural do banco para o domínio canônico, com estratégia additive-first, backfill auditável, cutover progressivo e cleanup seguro.

## 1) Mudanças estruturais consolidadas

- M1 Pessoas Operacionais
  - `pilotos.origem_vinculo` (`vinculado_tripulante|autonomo_migracao`).
  - coerência mínima entre `origem_vinculo` e `tripulante_id`.
- M2 Treinamento e Habilitação
  - `treinamentos.origem_modelo` formalizado e normalizado.
  - periodicidade não-negativa e sincronização `tipos_treinamento.periodicidade_meses <- segmentos_teoricos`.
  - semântica de `sem_validade` (periodicidade=0) com `data_vencimento = NULL`.
- M3 Missão/Pernoite
  - `pernoites_operacionais.origem`, `estado`, `justificativa`, `substitui_pernoite_id`.
  - deduplicação por precedência manual > auto.
  - unicidade parcial por escopo para registros ativos.
- M4 Produtividade/Competência
  - `produtividade_competencias` formalizada e indexada.
  - seed de competências ausentes por eventos históricos.
- Governança transversal
  - reconciliação via script de consistência.
  - trilha de backfill idempotente via script dedicado.

## 2) Classificação por tipo de intervenção

- additive
  - novas colunas/campos explícitos de origem/estado/vínculo.
  - índices de suporte para leitura e reconciliação.
- backfill
  - normalização de enums/estados antigos.
  - deduplicação semântica em pernoites ativos.
  - seed de competências faltantes.
  - alinhamento de periodicidade e vencimento em M2.
- constraint
  - checks de enum e coerência de vínculo.
  - constraints de periodicidade >= 0.
- cutover
  - convergir validação de produção em `run_db_consistency.py`.
  - bloquear promoção se pendências críticas > 0.
- cleanup
  - remover fluxos legados só após janela de uso legado zero.

## 3) Ferramentas operacionais

- Validação estrutural + reconciliação de domínio:
  - `python scripts/database/run_db_consistency.py --json`
- Backfill auditável idempotente:
  - dry-run: `python scripts/database/run_domain_backfill.py --json`
  - apply: `python scripts/database/run_domain_backfill.py --apply --json`
- Reparo controlado (homologação):
  - `python scripts/database/run_domain_backfill.py --repair --apply --json`

## 4) Rollout recomendado em fases

1. Preparação (additive-first)
   - subir versão com migrações idempotentes.
   - validar schema mínimo (`schema_consistency_report`).
2. Backfill técnico
   - executar `run_domain_backfill.py` em dry-run.
   - aplicar em janela controlada.
3. Janela de observação
   - manter monitoramento e reconciliação diária.
   - checar estabilidade de contagens e ausência de novos drift checks.
4. Cutover funcional
   - liberar apenas writers canônicos.
   - travar release se consistência falhar.
5. Cleanup
   - remover compatibilidade legada somente após uso legado = 0 por período mínimo.

## 5) Reconciliação pós-migração

- Obrigatórios
  - `schema.is_consistent = true`.
  - `data.total_issues = 0`.
  - `data.total_errors = 0`.
- Amostragens críticas
  - pernoites manuais com justificativa.
  - ausência de pernoites ativos duplicados por escopo.
  - competências existentes para toda referência operacional ativa.
  - consistência `pilotos.origem_vinculo` x `tripulante_id`.
  - coerência de vencimento vs periodicidade em treinamento segmentado.

## 6) Rollback físico vs contenção lógica

Rollback físico pode ser inviável após backfill. Estratégia padrão:
- congelar writes sensíveis temporariamente;
- reaplicar backfill idempotente;
- forçar reconciliação com `run_db_consistency.py`;
- abrir intervenção manual apenas para exceções com evidência.

## 7) Critério de pronto para cleanup final

- 0 pendências em dry-run de backfill por janela mínima acordada.
- 0 erros/pendências no gate de consistência.
- writers legados sem tráfego real.
- evidência operacional assinada para aprovação de remoção.
