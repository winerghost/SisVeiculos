# supabase/ops: ferramentas operacionais (NÃO são migrations)

Esta pasta **não** é lida pelo `supabase db push`. Os arquivos SQL são colados à mão no SQL Editor do Supabase (papel `postgres`).

| Arquivo | Para quê |
|---|---|
| `limpar_dados_de_teste.sql` | Apaga **uma vez**, antes do uso real, os dados operacionais dos testes e (opcional) as contas que não são admin ativo. Por padrão é um **ensaio** que não apaga nada. Não mexe em `storage.*`. |
| `lacrar_producao.sql` | Grava o lacre (`comment on database ... 'sisveiculos:lacrado'`). Com o lacre, a limpeza (SQL e Storage) recusa. |
| `backend/app/ops/limpar_storage.py` (fora desta pasta) | Apaga os **arquivos** dos buckets. Roda dentro do container do backend. Só executa depois do SQL (confere o banco). |

Passo a passo para quem não é técnico: [`docs/limpeza-pre-lancamento.md`](../../docs/limpeza-pre-lancamento.md) e o guia em PDF [`docs/limpeza-geral-producao.pdf`](../../docs/limpeza-geral-producao.pdf) (fonte `docs/limpeza-geral-producao.html`; gerar em `frontend/` com `node scripts/gerar-pdf-limpeza.mjs`). Mudou o procedimento: atualize os três. O PDF anterior a 23/11/2026 está desatualizado.

## Ordem

1. **Confirmação por escrito (P1)**: o dono confirma que todas as requisições/viagens são fictícias e que nenhum BI/Looker as usa como reais. Se houver dado real: não rodar, lacrar e tratar à parte. Abrir a ata (data, responsável, modo, números, data de descarte do backup).
2. **Backup obrigatório e cifrado**: pg_dump/export feito agora (mesmo com backup diário), cifrado (`age`/`gpg`), fora da VPS, do repositório e de nuvem pessoal, acesso restrito, descarte com data marcada na ata (ex.: D+30 após o lançamento validado). O dump tem `auth.users`, sessões/refresh tokens, telefones, localizações e auditoria: é segredo. Backups/PITR do Supabase de antes da limpeza seguem com os dados até expirarem; não restaurar depois do lançamento sem nova limpeza.
3. **Migrations e VPS**: confira com `supabase migration list` que nada está pendente, inclusive as do trajeto no mapa (`20261211120000`, `20261211120100`, `20261211120200`); sem as tabelas `requisicoes_trajetos`, `avaliacoes_viagem` (`20261213120000`), `mensagens_requisicao` e `mensagens_ocultacoes` (`20261214120100`) o script recusa (LD004). **M3:** antes de qualquer `db push`, commitar sem editar as 5 migrations de BI já aplicadas (`20261121235930`, `20261122001018`, `20261122003423`, `20261123140254`, `20261123143344`); sem elas no git, o `db push` aborta ("Remote migration versions not found in local migrations directory"). Pendência: `supabase db push` pelo pipeline. Depois `git pull` + `docker compose up -d --build` na VPS (o `limpar_storage` mudou).
4. **Janela**: não rodar entre **00:10 e 00:50 (Brasília)**. Os jobs `pg_cron` de expurgo rodam 03:17, 03:23 (dia 1), 03:27, 03:33 (dia 1), 03:41, 03:43 (dia 1) e 03:47 (dia 1) UTC; parar o backend não para o cron, e o job pode bloquear a limpeza ou estourar o `lock_timeout` (rollback seguro, mas confuso). Conferência opcional, só leitura: `select jobname, schedule from cron.job` (previstos 7, os mais novos `expurgar-comentarios-avaliacao` e `expurgar-mensagens`; havia 2 na última leitura; tratar à parte por migration nova).
5. **BI antes**: `alter role looker_reader nologin;`.
6. **Parar o backend**: `docker compose stop backend`.
7. **Ensaio SQL**: rodar `limpar_dados_de_teste.sql` como está (ou só com `v_manter_usuarios := false` no modo só admins). Sai o erro `ENSAIO: nada foi apagado` com o modo, contagens por tabela, contas apagadas/mantidas, arquivos por bucket e o total para `v_confere_total`.
8. **Execução SQL**: `v_executar := true`, `v_confirmacao` (tabela abaixo) e `v_confere_total := <total do ensaio>`. O resumo começa com a linha `MODO`.
9. **Religar o backend**: `docker compose start backend` (o Storage roda nele).
10. **Ensaio Storage**: `docker compose exec backend python -m app.ops.limpar_storage [--apagar-usuarios]`.
11. **Execução Storage**: o mesmo com `--executar`; frase `APAGAR ARQUIVOS ofwvoztarroglekfwohs` (stdin ou `--confirmacao`). A ordem SQL→Storage é imposta: recusa se o banco ainda tiver `requisicoes` ou `checklist_fotos` (ver Storage).
12. **Conferência**: login do admin real, lista vazia, veículo livre, ensaio do Storage sem nada a apagar em `checklists`.
13. **BI depois**: trocar a senha do `looker_reader` (fora do git, de snippet e da ata), `alter role looker_reader login;`, atualizar a fonte e os dados no Looker Studio (0 viagens), apagar extrações, PDFs e agendamentos de e-mail com dados de teste.
14. **n8n**: apagar as execuções do workflow SisVeiculo até a data da limpeza, zerar o store de dedup de `X-Evento-Id` (ids uuid4, não colidem), limpar destinos (planilhas/mensagens) e conferir a retenção de execuções (`EXECUTIONS_DATA_PRUNE`/`EXECUTIONS_DATA_MAX_AGE` ou equivalente).
15. **Lacre** no lançamento: `lacrar_producao.sql` com `'LACRAR PRODUCAO ofwvoztarroglekfwohs'`.
16. **Encerrar**: apagar os snippets do Studio (limpeza, senha do `looker_reader`, lacre), fechar a ata e, na data marcada, descartar o backup e registrar.

## Parâmetros de `limpar_dados_de_teste.sql`

| Parâmetro | Padrão | Efeito |
|---|---|---|
| `v_executar` | `false` | `false` = ensaio (faz tudo e desfaz). |
| `v_confirmacao` | `''` | Frase exata (abaixo). |
| `v_confere_total` | `-1` | Total do ensaio; `-1` nunca vale (LD007 se não bater). |
| `v_ref_esperado` | `'ofwvoztarroglekfwohs'` | Entra na frase; o banco não confere o ref. |
| `v_manter_usuarios` | `true` | `false` = apaga todas as contas que não são admin ativo. |
| `v_apagar_auditoria` | `true` | `false` = preserva a auditoria inteira (considerar no modo A: decisão do dono em aberto). |
| `v_lacrar` | `false` | `true` = grava o lacre ao fim da execução. |

Parâmetro `NULL` é recusado (LD003). Ensaio e execução têm de usar o **mesmo modo** (`v_manter_usuarios` e `v_apagar_auditoria`): o total muda com o modo.

Códigos: LD002 lacrado · LD003 frase/parâmetro nulo · LD004 estrutura inesperada, sem permissão, relação não classificada (inclusive em `bi`/`privado`) ou listas internas do script inconsistentes · LD005 verificação final · LD006 lacre recusado · LD007 total não bate · LD008 nenhum admin ativo · LD009 linha mantida aponta para conta a apagar.

**Frase de confirmação** (reflete o que será apagado): `APAGAR DADOS DE TESTE <ref>`, mais ` E AUDITORIA` se `v_apagar_auditoria = true`, mais ` E USUARIOS` se `v_manter_usuarios = false`.

| `v_manter_usuarios` | `v_apagar_auditoria` | Frase |
|---|---|---|
| `true` | `true` (padrão) | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E AUDITORIA` |
| `true` | `false` | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs` |
| `false` | `true` | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E AUDITORIA E USUARIOS` |
| `false` | `false` | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E USUARIOS` |

## Classificação

Toda tabela **fora dos schemas do Supabase** tem de estar classificada. Hoje são as 25 de `public`:

- **Sempre apagadas:** `requisicoes`, `requisicoes_arquivadas`, `requisicoes_trajetos` (trajeto no mapa; exige as migrations `20261211120000`, `20261211120100` e `20261211120200`), `avaliacoes_viagem` (exige `20261213120000`), `mensagens_ocultacoes` e `mensagens_requisicao` (exigem `20261214120100`), `checklists`, `checklist_fotos`, `notificacoes`, `localizacoes_viagem`, `envios_email`, `ia_uso`, `acessos_login`, `desafios_webauthn`, `reautenticacoes_webauthn`.
- **Auditoria:** `auditoria` apagada por padrão; fica só a linha da própria limpeza (`acao_administrativa` / `limpeza_pre_lancamento`, só contagens, sem PII).
- **Dependem de `v_manter_usuarios`:** `perfis`, `convites`, `perfil_fotos`, `push_inscricoes`, `credenciais_webauthn` (e `auth.users`).
  - `true`: tudo mantido.
  - `false`: apaga `perfis` + `auth.users` (dependências em `auth.*` pelo cascade do Auth) de quem não é admin ativo, e as `perfil_fotos`, `push_inscricoes` e `credenciais_webauthn` dessas contas; apaga **todos** os `convites`. Recusa se não houver ao menos 1 admin ativo (LD008) ou se alguma linha que fica apontar para conta a apagar (LD009).
- `requisicoes_arquivadas` não tem gatilho de DELETE (desarquivar já é DELETE).
- **Sempre mantidas:** `veiculos` (com km atual), `configuracoes`, `ia_configuracoes`, `saudacoes`.

Recusa com LD004 (`ESTRUTURA INESPERADA`):
- tabela de `public` fora dessa lista;
- qualquer relação `r`/`p`/`m` (tabela, partição, view materializada) nos schemas `bi` ou `privado`, ou view materializada (`m`) em `public`. Hoje `bi` só tem views (`vw_viagens`, `vw_requisicoes`) e `privado` só funções, que passam;
- arrays paralelos do script (`v_esquemas`, `v_tabelas`, `v_gatilhos`, `v_filtros`, `v_grupos`) com tamanhos diferentes, ou ordem de FKs errada (`auditoria` depois de `perfis`, ou `perfis` depois de `auth.users`). As posições (`perfis`, `auditoria`, `users`) são calculadas com `array_position`, sem índice fixo.

**LD009 e remédios.** Com `v_manter_usuarios = false`, recusa se uma linha que fica aponta para conta a apagar, pela FK. A mensagem traz só `tabela.coluna=contagem`.
- `auditoria.*`: voltar `v_apagar_auditoria := true`.
- `saudacoes.criado_por`/`decidido_por`, `perfil_fotos.criada_por`/`removida_por`: reativar como admin a conta citada antes da limpeza, ou usar o modo A.
- Em todos: refazer o ensaio (o total muda).

**Sequências não reiniciam (de propósito).** `auditoria.id` e `ia_uso.id` (`generated always as identity`) não recebem `RESTART`: `atualizacoes_versao` usa `max(auditoria.id)` como marcador de mudança, e reiniciar poderia repetir um marcador antigo e deixar clientes sem atualizar. Depois da limpeza os ids continuam acima de zero. Não acrescente `RESTART IDENTITY`.

## Travas (mantidas)

- Ensaio por padrão; execução exige frase + total do ensaio.
- Lacre `sisveiculos:lacrado` recusa sempre (LD002); `sisveiculos:descartavel` marca o banco local de testes e nunca é sobrescrito pelo lacre (LD006).
- Transação única com `lock_timeout` de 15 s: qualquer erro desfaz tudo.
- Gatilhos de proteção são desligados **pelo nome**, religados **no mesmo modo de antes** (`ENABLE ALWAYS` ou `ENABLE`) e o estado de todos os gatilhos de `public` é comparado no fim (LD005 se mudar). Gatilhos de TRUNCATE nunca são tocados.
- No fim confere: ≥ 1 admin ativo e contagens das mantidas iguais às do ensaio.
- Resumo final começa com a linha `MODO` (modo e auditoria apagada/preservada), para quem fotografa o resultado.
- Mensagens e logs só com contagens (LGPD).

## Storage (`app.ops.limpar_storage`)

- Usa `SUPABASE_URL` e a `service_role` já presentes no container; o ref vem de `SUPABASE_URL`. Nunca imprime segredos, URLs assinadas nem caminhos com id de pessoa: só contagens por bucket.
- `checklists`: esvaziado. `avatares`: fica só a foto **vigente** de cada perfil (`perfil_fotos.removida_em IS NULL`); apaga órfãos (sem linha em `perfil_fotos`), uploads temporários `tmp/` com mais de `IDADE_MIN_STAGING` (60 min) e fotos já trocadas/removidas. Com `--apagar-usuarios`, apaga também as vigentes de quem não é admin ativo. Outros buckets: só reportados.
- **Ordem SQL→Storage imposta:** `--executar` recusa (saída 2) se `checklist_fotos` ou `requisicoes` tiverem linhas. Também protege o uso real: depois da primeira requisição real, a execução recusa mesmo sem lacre.
- No ensaio, as mesmas travas aparecem como `AVISO (a execução seria recusada): ...`. Falha ao ler o banco na execução também recusa (falha fechada).
- **Modo B conferido:** com `--apagar-usuarios`, recusa se não houver admin ativo (espelha o LD008) ou se existir perfil que não é admin ativo (o SQL do modo B não rodou ou rodou no modo A).
- **Plano relido:** depois da frase e logo antes de remover, relê as fotos vigentes e os admins ativos e tira do plano o que virou vigente. Staging `tmp/` recente (abaixo da idade mínima) nunca entra no plano.
- **Conferência:** conta só os caminhos do plano original que não foram removidos. Arquivo novo surgido durante a execução, ou que virou vigente, sai como `INFO:`, sem `FALHA`; sobra do plano sai como `ATENÇÃO: N arquivo(s) do plano não foram apagados` (saída 1).
- Recusa se o banco estiver lacrado. O lacre é lido pela RPC `public.ops_banco_lacrado()` (só `service_role`); migration `20261129120000_ops_banco_lacrado` (`security definer`, só devolve booleano, `true` se o comentário contém `sisveiculos:lacrado`). Sem ela o ensaio avisa e `--executar` recusa (falha fechada).
- Saída: `0` ok; `2` recusado (nada apagado); `1` falha (pode ter apagado parte; rode o ensaio, confira e só então execute de novo).
- A frase é a mesma nos dois modos.
- A contagem por bucket do SQL inclui os `.emptyFolderPlaceholder`; a do Storage não. Diferença pequena é normal.
- Container `read_only`, não-root (uid 10001) e com `PYTHONDONTWRITEBYTECODE=1`: o comando não escreve em disco (só `/tmp`, que é tmpfs).

## Fora do alcance do script (passos manuais ou retenção)

- **BI/Looker:** as views `bi.*` esvaziam sozinhas, mas cache, extrações, PDFs, agendamentos e a senha do `looker_reader` ficam no Google (passos 5 e 13).
- **n8n:** execuções com payload completo, dedup, destinos (passo 14). Mensagens de WhatsApp e e-mails já enviados não são apagáveis.
- **Backups/PITR do Supabase** e o dump do passo 2 (descarte com data).
- Logs do SMTP, logs de Auth/API do Supabase, inscrições de push em FCM/APNs/Mozilla (avisos genéricos): expiram pela retenção de cada provedor.
- `pg_cron`, funções de expurgo e `auth.sessions`/`auth.audit_log_entries` além do cascade do Auth ao apagar contas no modo só admins.

## Avisos

**NUNCA** rode depois de haver uso real. O script não distingue dado real de fictício: a garantia é a confirmação escrita do passo 1. Exceção única pré-lançamento ao "sem DELETE físico / auditoria append-only": dados fictícios, gatilhos religados e verificados.

**Lacre:** protege contra erro e esquecimento, **não contra má-fé** (o dono desfaz com `comment on database postgres is 'default administrative connection database';`), e pode se perder em restore ou recriação do projeto.

Testes: `supabase/tests/test_ops_limpeza.py` (só banco local descartável, marcador `sisveiculos:descartavel`), `supabase/tests/test_ops_banco_lacrado.py` (RPC do lacre) e `backend/tests/test_ops_limpar_storage.py` (Storage com cliente falso).
