# Resultado F2: Storage (2026-11-23)

Arquivos alterados: `backend/app/ops/limpar_storage.py` e `backend/tests/test_ops_limpar_storage.py`. Nenhuma migration, nenhum outro arquivo.

## O que mudou
- **A-1 (modo B):** com `--apagar-usuarios`, a execução é recusada (saída 2) se não houver admin ativo ou se `perfis` ainda tiver conta que não é admin ativo. A mensagem mostra só a contagem e manda rodar antes o SQL no modo B ou usar o modo A. Novo `FonteBanco.contagem_perfis_nao_admin()`, calculado como total de perfis menos os admins ativos (`count=exact`).
- **A-2, opção (a):** a execução é recusada se `checklist_fotos > 0` ou `requisicoes > 0` ("rode antes o SQL de limpeza"). Novos `contagem_checklist_fotos()` e `contagem_requisicoes()`. Se uma contagem não puder ser lida (`count` nulo ou erro), a execução também é recusada: falha fechada, o script nunca presume zero.
- **Onde as travas valem:** na execução, elas são conferidas antes do plano e de novo logo depois da frase, imediatamente antes de remover. No ensaio, elas não recusam: aparecem como `AVISO (a execução seria recusada): ...` e o ensaio continua mostrando as contagens.
- **M-1:** depois da frase, o script relê `caminhos_fotos_vigentes()` e `admins_ativos()` e tira do plano de `avatares` o que deixou de ser apagável. A releitura só remove itens do plano, nunca acrescenta. Quando isso acontece, sai a linha `INFO: N arquivo(s) viraram foto vigente...`. O staging `tmp/` só é apagado se tiver mais de `IDADE_MIN_STAGING` (60 min), contados pela data mais recente entre `created_at` e `updated_at` da listagem. Staging sem data fica.
- **M-2:** a conferência final cobra só os caminhos que estavam no plano executado (`plano ∩ listagem atual`). Se algum ficou, a saída é 1 e a mensagem pede para rodar o ensaio e conferir antes de executar de novo. Arquivo que surgiu durante a limpeza vira `INFO` e não gera FALHA.
- Todas as saídas novas mostram só contagens. Os testes conferem que nenhum uid, caminho ou segredo aparece.

## Validação
- `pytest tests/test_ops_limpar_storage.py`: 34 passaram. São 17 novos: A-1, A-2, mudança entre o plano e a frase, idade do staging, conferência e adaptador de contagem.
- `ruff check` e `black --check` nos dois arquivos: ok.

## O que não foi possível validar
- Não rodou contra nenhum Supabase real (por regra). Faltam três confirmações:
  - que `select("id", count="exact").limit(1)` devolve `count` preenchido nas três tabelas com `service_role`;
  - que a listagem do Storage traz `created_at`/`updated_at` em ISO 8601. Se não trouxer, o staging nunca é apagado, mas não há risco de apagar demais.
  - Sugestão: rodar o ensaio num projeto descartável.
- Python local é 3.11 (o container usa 3.12). O black avisou que não conseguiu fazer a checagem de equivalência; o código não usa nada exclusivo de 3.12. O mypy não está instalado localmente.

## Fora do escopo (não implementado)
- B-2 (reler o lacre antes de remover), B-3 e B-4 restantes, frase `... E USUARIOS` no modo B.
- O texto do doc (`docs/limpeza-pre-lancamento.md:59`, `:154` e `:194`) é da F3. Ele ainda diz que `checklists` é "sempre esvaziado" e que é "seguro rodar de novo". Precisa citar as recusas novas, o AVISO do ensaio e a idade mínima do staging.

## Deploy
Mudou `backend/`: `docker compose up -d --build` na VPS. Sem migration.
