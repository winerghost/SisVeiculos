# Plano de ação: limpeza geral do banco (2026-11-23)

Base: relatórios A1 (SQL), A2 (Storage) e A3 (LGPD) nesta pasta. O banco remoto tem as 21 tabelas de `public` classificadas e as 93 migrations aplicadas; o script atual **não tem defeito Alto**. Os riscos estão no processo e nas lacunas abaixo.

## Fase 2: implementação (3 frentes em paralelo, arquivos disjuntos)

| Frente | Agente | Arquivos | Itens |
|---|---|---|---|
| F1 SQL | db-supabase | `supabase/ops/limpar_dados_de_teste.sql`, `supabase/tests/test_ops_limpeza.py` | M1 recusar (LD004) relação `r/p/m` em `bi`/`privado`/matview em `public`; M2 posições calculadas (`array_position`) + recusa se arrays paralelos divergirem ou a ordem de FKs estiver errada; M4(b) LD009 também para `alterado_por` sem FK (`perfis`, `veiculos`, `configuracoes`, `ia_configuracoes`); B1 linha MODO no resumo; B6 comentário "sequências não reiniciam"; M5/B9 testes |
| F2 Storage | backend-flask | `backend/app/ops/limpar_storage.py`, `backend/tests/test_ops_limpar_storage.py` | A-1 modo B recusa se existir perfil que não é admin ativo; A-2(a) execução recusa se `checklist_fotos`/`requisicoes` > 0; M-1 reler vigentes antes de remover e só apagar staging com idade mínima; M-2 conferência só do que estava no plano |
| F3 Docs | general-purpose | `docs/limpeza-pre-lancamento.md`, `supabase/ops/README.md`, `docs/limpeza-geral-producao.html` | P1 confirmação de que nada é real/BI; backup cifrado e descarte (A3-A3); passo BI/Looker (`looker_reader` nologin, atualizar fonte, trocar senha); passo n8n; janela do pg_cron; "toda tabela fora dos schemas do Supabase"; remédios do LD009; ordem SQL→Storage imposta; M3 (migrations BI sem commit) |

## Fase 3: verificação
1. pytest do backend (`test_ops_limpar_storage.py`); ruff e black.
2. Testes SQL (`test_ops_limpeza.py`) **somente em banco descartável** marcado `sisveiculos:descartavel`; nunca em produção.
3. `revisor-seguranca` relê o diff (somente leitura).
4. PDF: regenerar com `frontend/scripts/gerar-pdf-limpeza.mjs` (decisão do dono).

## Decisões que ficam com o dono (não implementadas)
- **P1:** as 61 requisições e as 46 viagens do Looker são todas fictícias? Se houver dado real, não rodar.
- **A3-A1 (LGPD):** `bi.vw_viagens` expõe solicitante, trajeto e motorista sem exceção aprovada no CLAUDE.md: aprovar e registrar, ou migration nova pseudonimizando.
- **M3:** commitar as 5 migrations de BI (já aplicadas no banco) antes de qualquer `db push`.
- **A3-M2:** `v_responsavel` obrigatório na auditoria da limpeza (autoria) e trilha do Storage.
- **A3-M3:** manter ou não a auditoria no modo A.
- **B5:** só 2 dos 4 jobs pg_cron aparecem no banco; conferir `cron.job`.

## Deploy
Nenhuma migration. Mudou `backend/`: `docker compose up -d --build` na VPS. O SQL de `supabase/ops` é colado no SQL Editor (não vai para a VPS).
