# Resultado F3 (Docs): 2026-11-23

Arquivos alterados (só estes): `docs/limpeza-pre-lancamento.md`, `supabase/ops/README.md`, `docs/limpeza-geral-producao.html`. Nenhum commit. Nada foi rodado no banco. O PDF **não** foi regenerado.

## O que mudou

- **O passo a passo passou a ter 16 passos, numerados igual nos três arquivos:**
  1. confirmação escrita
  2. backup
  3. migrations/VPS
  4. horário
  5. Looker `nologin`
  6. parar o backend
  7. ensaio do SQL
  8. execução do SQL
  9. religar o backend
  10. ensaio do Storage
  11. execução do Storage
  12. conferência
  13. BI/Looker
  14. n8n
  15. lacre
  16. snippets, ata e descarte
- **P1:** passo 1 novo. O dono confirma por escrito que tudo é fictício e que nenhum BI usa esses dados como reais. Se houver dado real, não rodar e lacrar. Começa uma ata, sem dado pessoal. O aviso deixa claro que o script não distingue dado real de fictício.
- **Backup (A3-A3):** obrigatório e cifrado (`age`/`gpg`). Fica fora da VPS, do repositório e de nuvem pessoal. O descarte tem data na ata (D+30) e é registrado no passo 16. Os backups e o PITR do Supabase guardam os dados até expirarem. Não restaurar depois do lançamento.
- **M3:** commitar sem editar as 5 migrations de BI antes de qualquer `db push`. O passo 3 virou conferência (`supabase migration list`) mais `--build` na VPS, porque o Storage mudou.
- **pg_cron:** não rodar entre 00:10 e 00:50 (Brasília); os jobs rodam 03:17, 03:23, 03:27 e 03:41 UTC. Conferência de `cron.job` só leitura (havia 2 de 4).
- **BI/Looker:** `alter role looker_reader nologin` antes e, depois, nesta ordem:
  1. trocar a senha, fora do git, de snippet e da ata;
  2. religar com `login`;
  3. atualizar a fonte e conferir 0 viagens;
  4. apagar extrações, PDFs e agendamentos.
- **n8n:** passo 14:
  1. apagar as execuções;
  2. zerar o dedup;
  3. limpar os destinos;
  4. conferir a retenção.

  Aviso: WhatsApp e e-mail já enviados não se apagam.
- **Comportamento novo do F1:**
  - LD004 para tabela ou view materializada em `bi`/`privado` e para view materializada em `public` ("toda tabela fora dos schemas do Supabase").
  - LD004 se as listas internas do script estiverem inconsistentes.
  - LD009 também para os `alterado_por` sem FK, com remédio para cada causa: auditoria, `alterado_por`, saudações e fotos.
  - Linha `MODO` no resumo.
  - Sequências não reiniciam, de propósito.
- **Comportamento novo do F2:**
  - A ordem SQL→Storage passa a ser imposta: a execução recusa se houver `requisicoes`/`checklist_fotos`.
  - O modo B recusa sem admin ativo ou com conta que não é admin ativo.
  - Falha ao conferir o banco recusa.
  - O ensaio mostra `AVISO (a execução seria recusada)`.
  - Staging só sai com mais de 60 min, e as fotos vigentes são relidas antes de apagar.
  - A conferência olha só o plano: `INFO:` não é erro e o novo `ATENÇÃO: N arquivo(s) do plano não foram apagados`.
  - O doc manda rodar o ensaio antes de repetir.
- **"Fora do escopo" ampliado:** Looker, n8n, backups, SMTP, logs do Supabase e push.
- **Auditoria no modo A (A3-M3):** citada como decisão do dono em aberto, sem mudar o padrão.
- **Data de versão:** o HTML está datado de 23/11/2026. O md e o README avisam que um PDF anterior a essa data está desatualizado.

## Validação

- HTML conferido com um parser: tags balanceadas, 16 passos e âncoras do sumário batendo.
- Referências a número de passo revisadas nos três arquivos.
- Os textos de mensagem do F2 foram conferidos no diff atual de `limpar_storage.py` e estão alinhados.
- ruff, black e pytest não se aplicam: nenhum código foi alterado nesta frente.

## O que não foi possível validar

- **F1 em andamento:** no momento da leitura, o SQL já tinha o LD004 de `bi`/`privado`, as listas inconsistentes, `v_sem_fk` e o comentário das sequências, mas **ainda não tinha a linha `MODO` no resumo final** (B1). Os documentos já a descrevem (passos 7 e 8). Se o F1 não a incluir, tirar essa menção.
- O texto exato da mensagem do LD009 (`tabela.coluna=N`) não foi conferido no SQL final.
- O PDF (`docs/limpeza-geral-producao.pdf`) ficou desatualizado. Regenerar com `node scripts/gerar-pdf-limpeza.mjs` em `frontend/` é decisão do dono.
- Os comandos manuais (`alter role looker_reader nologin/login`, troca de senha, limpeza do n8n e do Looker) não foram executados, de propósito.
- O remédio "salvar de novo com o admin real" para `perfis.alterado_por` não foi testado. Se a regra de não editar a si mesmo atrapalhar, use outro admin ou o modo A.

## Deploy

Esta frente não precisa de deploy: só mudou documentação, sem `--build` e sem `db push`. O `--build` citado no passo 3 vem da mudança do F2 em `backend/`.
