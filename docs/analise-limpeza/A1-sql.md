# A1 — Análise do SQL de limpeza pré-lançamento vs. migrations

Data: 2026-11-23. Escopo: `supabase/ops/limpar_dados_de_teste.sql`, `supabase/ops/lacrar_producao.sql`, `supabase/ops/README.md`, `docs/limpeza-pre-lancamento.md` e `supabase/tests/test_ops_limpeza.py`, comparados com as 93 migrations de `supabase/migrations/` (inclusive as 5 de BI não rastreadas, `20261121235930` a `20261123143344`, e `20261206`–`20261208`).
Fontes: leitura do repositório e leitura do banco remoto pelo MCP (`list_tables` e `list_migrations`; nenhuma escrita).
Somente análise: nenhum arquivo fora desta pasta foi alterado. Deploy: nada a fazer (sem `--build`, sem `db push`).

## Resumo

- **O script continua correto para o banco atual.** O banco remoto tem 21 tabelas em `public`, exatamente as 21 classificadas, e as 93 migrations aplicadas (incluindo as 5 de BI). Todos os gatilhos nomeados existem. Não há outro gatilho de DELETE nas tabelas apagadas. A ordem dos DELETE respeita todas as FKs (todas são `on delete restrict`). Não há gatilho em `auth.users` nem `pg_net`.
- **As migrations novas não quebram a limpeza:**
  - BI (`bi.vw_viagens`, `bi.vw_requisicoes`, role `looker_reader`): só views, sem dados próprios.
  - `20261206`/`20261207`: gatilhos de INSERT/UPDATE (`trg_push_inscricoes_logout`, `trg_perfis_limpa_marca_push_logout`), que entram na fotografia de gatilhos e não disparam em DELETE.
  - `20261208`: só índice e função.
- **Nenhum defeito Alto no script.** Há 1 risco Alto de **processo**, 5 achados Médios (robustez e cobertura) e alguns Baixos.

| # | Prioridade | Achado |
|---|---|---|
| P1 | **Alto** (processo) | Há sinais de uso real em produção (BI/Looker já consome as viagens) |
| M1 | Médio | Classificação só olha tabelas comuns de `public`; ignora outros schemas e materialized views |
| M2 | Médio | Índices fixos no código (`v_antes[16]`, `i_perfis`, `v_n`, fatia `[1:v_n-1]`) e resumo final escrito à mão |
| M3 | Médio | As 5 migrations de BI não estão no git: o `db push` do pipeline (passo 2 do runbook) vai falhar |
| M4 | Médio | O LD009 só enxerga FKs; colunas `alterado_por` sem FK ficam apontando para contas apagadas no modo B |
| M5 | Médio | O teste não cobre o LD009 fora da auditoria, relações fora de `public` nem a consistência estática |
| B1–B9 | Baixo | Documentação, resumo, pg_cron, identities, BI a jusante, recursos pendentes e higiene dos testes |

---

## Alto

### P1. Há sinais de uso real em produção (BI/Looker) antes da limpeza
- **Onde:**
  - `supabase/migrations/20261123140254_bi_vw_viagens_solicitante_trajeto.sql:51-60` e `20261123143344_bi_vw_viagens_km_texto.sql:51` usam como "esperado" **46 viagens e 2110 km** do banco de produção.
  - O MCP mostra `requisicoes` = 61, `auditoria` = 597, `acessos_login` = 302, `notificacoes` = 251, `push_inscricoes` = 26 e `auth.users` = 11.
  - Referências da limpeza: `limpar_dados_de_teste.sql:5` ("NUNCA rode depois que o sistema tiver dados reais") e `docs/limpeza-pre-lancamento.md:15`.
- **Problema:** existe um painel no Looker Studio montado sobre esses dados, com usuário só de leitura (`looker_reader`) e contagens de conferência. Isso indica que os dados já são consumidos como informação, talvez real. O script não sabe distinguir dado real de dado fictício: as travas (frase, total, lacre) só protegem contra engano de operação. Se as viagens forem reais, a execução as apaga de forma irreversível, junto com a auditoria (padrão `v_apagar_auditoria = true`).
- **Correção proposta:**
  1. Antes do ensaio, o dono confirma por escrito que **todas** as 61 requisições e as 46 viagens são fictícias. Se houver alguma real, **não rodar**: lacrar e tratar à parte.
  2. Acrescentar ao passo 1 do runbook (`docs/limpeza-pre-lancamento.md:66-69` e `supabase/ops/README.md:15`) a linha "Confirme que nenhum relatório/BI (Looker) usa estes dados como reais".
  3. Fazer o backup (pg_dump) **obrigatoriamente**, e não só "se não houver backup diário", porque a auditoria apagada não volta.

---

## Médio

### M1. A classificação só cobre tabelas comuns de `public`
- **Onde:** `supabase/ops/limpar_dados_de_teste.sql:222-230` (`s.nspname = 'public' and c.relkind in ('r','p')`). A promessa aparece em `docs/limpeza-pre-lancamento.md:53` ("Toda tabela do banco está classificada") e em `supabase/ops/README.md:61`.
- **Problema:**
  - As migrations de BI criaram um schema próprio (`20261121235930_bi_views_e_looker_reader.sql:5`) e já existe o schema `privado` (`20261107120500_convites.sql:24`).
  - Hoje `bi` só tem views e `privado` só tem funções, então não há dado escondido. Mas uma tabela ou **materialized view** nova em `bi` (cache comum para Looker) ou em `privado`, ou uma matview em `public` (relkind `m`), guardaria cópia dos dados de teste. O script não a recusaria (LD004 não dispara) e o resumo diria "tudo limpo".
  - A checagem de FKs (`:309-325`) também não pega uma cópia sem FK.
- **Correção proposta:** trocar o filtro por todos os schemas que não são do Supabase/sistema, incluindo matviews. Exemplo:
  ```sql
  where c.relkind in ('r','p','m') and not c.relispartition
    and s.nspname not in ('auth','storage','realtime','vault','cron','extensions','graphql','graphql_public',
                          'pgsodium','pgsodium_masks','net','supabase_functions','supabase_migrations',
                          'pg_catalog','information_schema','pg_toast')
    and s.nspname not like 'pg_temp%' and s.nspname not like 'pg_toast_temp%'
    and format('%I.%I', s.nspname, c.relname) <> all (<lista qualificada de apagadas + mantidas>)
  ```
  Ajustar o texto: "toda tabela **fora dos schemas do Supabase**". Alternativa mais simples: manter `public` e acrescentar uma recusa explícita se `bi` ou `privado` tiverem qualquer relkind `r`, `p` ou `m`. É menos genérica, mas não depende de lista de schemas do Supabase, que muda com o tempo.

### M2. Índices fixos e resumo final escrito à mão
- **Onde:** `supabase/ops/limpar_dados_de_teste.sql`:
  - `:123` `v_n constant int := 18`;
  - `:124` `i_perfis constant int := 17`;
  - `:226` `v_tabelas[1:v_n - 1]` (supõe que `auth.users` é a última entrada);
  - `:367` `v_aud_antes := v_antes[16]` (supõe que `auditoria` é a 16ª);
  - `:524` `v_alvo[v_n]` (supõe que `auth.users` é a última);
  - `:550-582`: resumo com 22 tabelas listadas à mão e numeradas.
- **Problema:** basta incluir uma tabela nova, como as 4 de abastecimento já previstas (B7), para ter de atualizar ~10 lugares em sincronia. Um índice que fique para trás não gera erro. Ele gera um resultado **errado e silencioso**, por exemplo:
  - `v_antes[16]` passa a ser outra tabela e a verificação da auditoria (`:487-492`) compara com o número errado;
  - com `i_perfis` errado, o LD009 roda antes ou depois do DELETE errado.
- **Correção proposta:**
  - Calcular as posições: `i_perfis := array_position(v_tabelas, 'perfis')`, `i_aud := array_position(v_tabelas, 'auditoria')`, `i_users := array_position(v_tabelas, 'users')` e excluir `auth.users` por esquema (`v_esquemas[g] = 'public'`), não pela fatia.
  - Logo no início, recusar com LD004 se `cardinality` de `v_esquemas`, `v_tabelas`, `v_gatilhos`, `v_filtros` e `v_grupos` não forem todas iguais, ou se `i_aud > i_perfis` ou `i_perfis > i_users` (ordem das FKs).
  - Resumo: gravar `set_config('sisveiculos.resumo', <jsonb tabela→linhas>)` no fim do bloco e no `select` final só expandir esse JSON. Assim o resumo deixa de ser uma lista paralela.

### M3. As 5 migrations de BI não estão no git, mas já estão no banco
- **Onde:** `git status` mostra `?? supabase/migrations/20261121235930_…`, `20261122001018_…`, `20261122003423_…`, `20261123140254_…` e `20261123143344_…`. O MCP `list_migrations` mostra as 5 já registradas no banco remoto. Cabeçalhos: `20261121235930_bi_views_e_looker_reader.sql:2` e `20261122001018_…:3` ("JA APLICADA no banco"). Passo afetado: `docs/limpeza-pre-lancamento.md:71-79` e `supabase/ops/README.md:16` (pré-requisito "`supabase db push` pelo pipeline").
- **Problema:** o checkout do CI não tem esses arquivos. O `supabase db push` encontra versões remotas que não existem localmente e aborta ("Remote migration versions not found in local migrations directory"). O passo 2 do runbook fica bloqueado. Além disso, as 5 foram aplicadas fora do pipeline, contra a regra do CLAUDE.md (Deploy: "Migrations: `supabase db push` pelo pipeline").
- **Correção proposta:**
  - O dono revisa e commita os 5 arquivos sem editá-los (o banco já tem essas versões) antes de qualquer `db push`.
  - Registrar no runbook que hoje **todas as 93 já estão aplicadas** (o passo 2 vira só uma conferência por `list_migrations` ou `supabase migration list`).
  - Detalhe menor: `20261123140254` e `20261123143344` têm `BEGIN;`/`COMMIT;` explícitos (`:7`/`:49` e `:5`/`:49`). Dentro da transação do CLI isso gera um aviso e encerra a transação mais cedo. Hoje é inofensivo, mas convém não repetir.

### M4. O LD009 só enxerga FKs: no modo "só admins" ficam UUIDs soltos
- **Onde:** `supabase/ops/limpar_dados_de_teste.sql:394-414` (só `pg_constraint` com `contype = 'f'` para `perfis`). Colunas sem FK nas tabelas que ficam:
  - `perfis.alterado_por` (`20261107120600_guarda_admin.sql:22`);
  - `veiculos.alterado_por` (`20261107121300_sem_select_direto_e_ator_auditoria.sql:118`);
  - `configuracoes.alterado_por` (`20261107120700_configuracoes.sql:22`);
  - `ia_configuracoes.alterado_por` (`20261108130000_ia_fundacao.sql:45`).
  Documentação: `docs/limpeza-pre-lancamento.md:33,189` e `supabase/ops/README.md:57`.
- **Problema:** no modo B, se a última alteração do veículo, das Configurações ou do perfil de um admin que fica foi feita por uma conta que será apagada (admin de teste depois rebaixado ou desativado), a linha mantida guarda o UUID de uma pessoa que não existe mais. Não quebra a integridade (não há FK) e a importação de dados regrava `alterado_por = p_admin` (`20261125120000_dados_importar_validacao_completa.sql:443,649`). Mas:
  - a tela ou o relatório que resolva "alterado por" passa a mostrar vazio;
  - fica um identificador pseudônimo de conta apagada (LGPD: dado mínimo).
- **Alternativas (decisão do dono):**
  - **(a) Aceitar e documentar.** Custo zero. Fica o UUID órfão em até 4 linhas.
  - **(b) Recusar como no LD009.** Estender o laço do LD009 com uma lista fixa de colunas sem FK (`perfis.alterado_por`, `veiculos.alterado_por`, `configuracoes.alterado_por`, `ia_configuracoes.alterado_por`). É seguro e só lê, mas obriga o operador a "regravar" a linha antes, por exemplo salvando de novo as Configurações com o admin real.
  - **(c) Anular no script.** Mais limpo no resultado, mas exige UPDATE em tabelas mantidas com gatilhos de validação (`trg_veiculos_validar`, `trg_veiculos_trava_comando` exigem admin ativo em `alterado_por`). Seria uma nova exceção às regras, mais arriscada.
  - Recomendação: **(b)**, com mensagem só de contagens. Em seguida, atualizar `docs/limpeza-pre-lancamento.md:189` com o remédio.

### M5. Lacunas de cobertura em `test_ops_limpeza.py`
- **Onde:** `supabase/tests/test_ops_limpeza.py:730-738` (LD009 só via `auditoria.ator_id`), `:811-825` (tabela desconhecida só em `public` e só `create table`), `:53-97` (listas copiadas do script, sem conferência cruzada).
- **Faltam:**
  1. **LD009 fora da auditoria:** modo B com `v_apagar_auditoria = true` e uma linha que fica apontando para conta a apagar:
     - `saudacoes.criado_por`/`decidido_por` de um admin depois desativado;
     - `perfil_fotos.criada_por`/`removida_por` de um admin que fica, mas com foto trocada por um admin de teste (`20261113120100_perfil_foto_troca_admin.sql:64`, `20261107122450_perfil_foto_remocao_admin.sql:86`).
     Esperado: LD009 sem apagar nada e mensagem `saudacoes.criado_por=1`.
  2. **Relação fora de `public` ou matview** (junto com M1): `create materialized view public.zz_mv as select 1` e `create table bi.zz_copia (id int)` devem recusar com LD004.
  3. **Consistência estática** (sem banco; pode ser um teste comum): extrair do texto do script os arrays `v_tabelas`, `v_gatilhos`, `v_filtros`, `v_grupos` e conferir:
     - tamanhos iguais e igual a `v_n`;
     - `v_tabelas[i_perfis] == 'perfis'` e `auditoria` na posição usada em `:367`;
     - cada tabela do resumo final (`:554-575`) presente nos arrays ou em `v_mantidas`;
     - o número "21" igual ao do cabeçalho `:14`, de `supabase/ops/README.md:51` e de `docs/limpeza-pre-lancamento.md:53`.
     Isso pega o M2 antes de ir para produção.
  4. **Se M4(b) for adotado:** teste de recusa para cada coluna `alterado_por`.

---

## Baixo

### B1. O resumo final não mostra o modo usado
- **Onde:** `supabase/ops/limpar_dados_de_teste.sql:550-582`. O modo só sai no NOTICE (`:546`), que o Studio pode não exibir, e na linha da auditoria.
- **Correção:** acrescentar uma linha `0, 'MODO', 0, '<manter usuarios|so admins>; auditoria <apagada|preservada>'` lida de um `set_config` local gravado no bloco. Para quem fotografa o resultado é a informação mais importante. A ordem do resumo (auditoria na 12ª linha) também difere da ordem do DELETE (16ª entrada); é só cosmético, mas alinhar ajuda a conferir com o ensaio.

### B2. Pré-requisitos do runbook desatualizados
- **Onde:** `supabase/ops/README.md:16`, `docs/limpeza-pre-lancamento.md:71-79` e `limpar_dados_de_teste.sql:37-38`.
- **Problema:** a lista não cita a `20261122120000_passkeys_webauthn` (sem ela faltam 3 das 11 tabelas "sempre apagadas", e o LD004 aparece com mensagem genérica de tabela inexistente). Hoje está tudo aplicado (MCP), mas o texto induz a pensar que basta a lista.
- **Correção:** trocar a lista por "todas as migrations do repositório aplicadas (confira com `supabase migration list`)" e manter só os exemplos com checagem específica no script (`:232-261`).

### B3. "Toda tabela do banco" é impreciso
- **Onde:** `docs/limpeza-pre-lancamento.md:53` e `supabase/ops/README.md:51`.
- **Correção:** escrever "toda tabela do schema `public` (21)". Se M1 for adotado, escrever "toda tabela fora dos schemas do Supabase".

### B4. Remédio do LD009 citado só para a auditoria
- **Onde:** `docs/limpeza-pre-lancamento.md:33,189` e `supabase/ops/README.md:40,57`.
- **Correção:** listar as outras causas possíveis e o remédio de cada uma: `saudacoes.criado_por`/`decidido_por`, `perfil_fotos.criada_por`/`removida_por` e, se M4(b), as colunas `alterado_por`. O remédio é reativar como admin a conta citada antes da limpeza ou usar o modo A. O cabeçalho do script (`:35-36`) já menciona "saudacoes, foto de admin"; falta só o guia.

### B5. pg_cron: janela de execução e jobs a menos
- **Onde:**
  - Jobs agendados nas migrations: `20261107122440_acessos_login_endurecimento.sql:279` (03:17 UTC), `20261110120000_notificacoes.sql:759` (03:27), `20261116120100_agenda_expurgo_localizacoes.sql:41` (03:23 do dia 1) e `20261120120000_web_push.sql:681` (03:41).
  - O MCP mostra `cron.job` com **2** linhas, contra 4 agendamentos previstos.
  - Runbook: `docs/limpeza-pre-lancamento.md:62,85-88`.
- **Problema:** parar o backend não para o cron. Se um expurgo cair durante a limpeza, ele espera o lock (o DISABLE TRIGGER pega SHARE ROW EXCLUSIVE, que conflita com o DELETE do job) ou faz a limpeza estourar o `lock_timeout` de 15 s e desfazer tudo. É seguro, mas confunde. A diferença de 2 jobs sugere que parte do expurgo (retenção LGPD) não está agendada em produção; isso é fora do escopo da limpeza, mas vale registrar.
- **Correção:** no passo 3 do runbook, "não rode entre 00:10 e 00:50 (horário de Brasília)". Abrir item separado para conferir `select jobname, schedule from cron.job` (só leitura) e reagendar o que faltar por migration nova.

### B6. Identities não são reiniciadas (correto, mas sem registro)
- **Onde:** `auditoria.id` (`20261107120400_transicoes_e_auditoria.sql:70`) e `ia_uso.id` (`20261108130000_ia_fundacao.sql:134`) são `generated always as identity`. O script não faz `RESTART`.
- **Problema:** nenhum, e é o certo. `atualizacoes_versao` usa `max(auditoria.id)` como marcador de mudança (`20261202120000_atualizacoes_versao.sql:21-27`). Reiniciar a sequência poderia repetir um marcador antigo e deixar clientes sem atualizar.
- **Correção:** documentar no cabeçalho do script e no README: "as sequências NÃO são reiniciadas de propósito (marcadores de atualização); IDs começam acima de zero após a limpeza". Isso evita que alguém "melhore" o script com `RESTART IDENTITY`.

### B7. Recurso pendente (abastecimento/manutenção) já cria trabalho na limpeza
- **Onde:** `supabase/pendentes/abastecimento_manutencao/migrations/20261107122500_…` cria `abastecimentos`, `manutencoes`, `abastecimentos_anulacoes` e `manutencoes_anulacoes`, com FKs para `requisicoes`, `veiculos` e `perfis`.
- **Problema:** se forem aplicadas antes da limpeza, o script recusa (LD004, tabela não classificada, e FK de tabela de fora para `requisicoes`). É o comportamento desejado, mas exige uma classificação decidida antes (operacional = "sempre apagadas", com gatilhos `trg_*_imutavel` e filhas antes das mães). As versões `20261107122500`–`122800` também são **mais antigas** que as já aplicadas; o `db push` exigirá `--include-all` ou renomear para uma versão nova (regra do projeto: migration nova, nunca editar).
- **Correção:** ao promover o recurso, atualizar na mesma mudança os arrays do script (de preferência depois do M2), o resumo, o "21" e o teste.

### B8. BI a jusante continua com dados de teste após a limpeza
- **Onde:** `bi.vw_viagens`/`bi.vw_requisicoes` (`20261123143344_bi_vw_viagens_km_texto.sql:7-44`, `20261121235930_…:46-64`) e os comentários de conferência com 46/2110.
- **Problema:** as views zeram sozinhas, mas o Looker Studio pode manter cache ou extrato, e quem olha o painel continua vendo as viagens de teste. Os comentários "esperado: 46 / 2110" perdem o sentido.
- **Correção:**
  - Acrescentar ao passo 9 (Conferência): "no Looker Studio, atualizar os dados da fonte e confirmar 0 viagens".
  - Opcional: incluir no resumo final duas linhas só de contagem, `bi.vw_viagens` e `bi.vw_requisicoes`, com `to_regclass` para não falhar se o schema não existir.

### B9. Higiene dos testes
- `supabase/tests/test_ops_limpeza.py:860`: o `finally` religa com `enable always` qualquer que seja o modo original. Se o gatilho nasceu em `'O'` (caso de `envios_email` e `ia_uso`, ver `:98`), o teste muda o estado do banco para os testes seguintes. Correção: ler `tgenabled` antes e restaurar igual.
- `:90-97`: `GATILHOS_TRUNCATE` lista 6 dos 21 `trg_*_sem_truncate`. A fotografia (`snapshot_gatilhos`) já cobre o estado, mas a lista explícita dá falsa sensação de completude. Correção: montar a lista por consulta (`tgname like 'trg\_%\_sem\_truncate'`).
- Novos gatilhos de `20261206`/`20261207` (`trg_push_inscricoes_logout`, `trg_perfis_limpa_marca_push_logout`, ambos `'A'`): cobertos só pela fotografia. Correção barata: em `popular()`, criar uma inscrição revogada com `revogada_por_logout = true` para um não admin e conferir no modo B que ela sai e que os dois gatilhos seguem `'A'`.
- Falta um teste de que, depois da limpeza, `bi.vw_viagens`/`bi.vw_requisicoes` continuam válidas (`select count(*)` = 0) e o `looker_reader` mantém só `SELECT` nelas. Hoje nada no script as toca; o teste protege contra uma mudança futura que as invalide.

---

## Conferido e sem problema

- **21 tabelas de `public`**, no banco remoto e nas migrations, iguais às classificadas: 11 sempre apagadas, auditoria, 5 de contas e 4 mantidas. `auth.users` à parte.
- **Gatilhos nomeados** (`:109-116`) existem nas migrations com evento DELETE. `trg_localizacoes_viagem_imutavel` foi recriado em `20261114120000:67` com o mesmo nome. Não há outro gatilho de DELETE nas tabelas do escopo: a checagem de `:298-307` está consistente.
- **Ordem do DELETE e FKs:** filhas antes das mães (`checklist_fotos` → `checklists` → `requisicoes`; `notificacoes`, `localizacoes_viagem`, `requisicoes_arquivadas` → `requisicoes`; `auditoria`, `convites`, `envios_email`, `ia_uso`, `acessos_login`, WebAuthn → `perfis` → `auth.users`). Todas as FKs são `on delete restrict`. A única FK composta (`checklist_fotos` → `checklists`) fica entre duas tabelas apagadas por inteiro. As FKs para `perfis` são de coluna única, então `conkey[1]` no LD009 (`:401`) basta.
- **Inserção final na auditoria** (`acao_administrativa`, tabela `perfis`): não gera notificação. O teste `:584-590` confirma `notificacoes` = 0 no resumo.
- **Schemas:**
  - `privado`: só funções. `dados_desligar_gatilhos` mexe em gatilhos de `requisicoes`, `checklists` e `localizacoes_viagem`, mas é transacional e só roda pela importação, com o backend parado.
  - `bi`: 2 views, sem tabela, matview ou sequência.
  - `looker_reader`: role sem dados. Só lê (ACCESS SHARE), não bloqueia o DISABLE TRIGGER nem o DELETE e tem `default_transaction_read_only`.
- **`lacrar_producao.sql`:** independente das migrations novas. Recusa nulo, lacrado, descartável, outro comentário e papel que não é dono. Sem achados.

## Observação fora do escopo (LGPD)

`bi.vw_viagens` passou a expor `nome_solicitante`, `trajeto` e o nome do motorista (`20261123140254_bi_vw_viagens_solicitante_trajeto.sql:37-38`, `20261122001018_…:35`) para uma role que **não passa pelo RLS** (`security_invoker = false`), consumida pelo Looker Studio (Google). O comentário da `20261122001018` registra a decisão do dono só para o nome do motorista. Para solicitante e trajeto, não há exceção aprovada no CLAUDE.md (seção Segurança/LGPD). Confirmar com o dono e registrar a exceção ou reverter por migration nova.
