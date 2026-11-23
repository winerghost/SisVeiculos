# Resultado F1 SQL: limpeza pré-lançamento (2026-11-23)

Frente F1 do `PLANO-DE-ACAO.md`. Arquivos alterados: **só** `supabase/ops/limpar_dados_de_teste.sql` e `supabase/tests/test_ops_limpeza.py` (autorizados pelo dono). Nenhuma migration criada ou editada. Nada commitado. Nada foi rodado contra o banco remoto: o MCP não foi usado nesta frente.

Decisões do dono: **1a** (M1: checar `bi`/`privado` e matview em `public`, sem lista de schemas do Supabase) e **2a** (M2: resumo final montado em JSON no bloco; `auth.users` e o lacre lidos de novo direto).

## O que mudou no script

| Item | Mudança |
|---|---|
| M1 | Matview (`relkind = 'm'`) em `public` nunca é classificada, então recusa com LD004. Tabela (`r`/`p`) ou matview em `bi` ou `privado` também recusa com LD004 e cita o nome. A mensagem antiga de `public` foi mantida. |
| M2 | `v_n`, `i_perfis`, `i_aud` e `i_users` agora são calculados com `cardinality`/`array_position`. As posições fixas sumiram: `v_antes[16]`, `v_alvo[v_n]` e a fatia `[1:v_n-1]`. `auth.users` sai da classificação pelo schema (`v_esquemas[g] = 'public'`). No início da seção 2 há uma nova recusa LD004 ("listas paralelas ... inconsistentes") quando: os 5 arrays têm tamanhos diferentes, há tabela repetida, há grupo inválido, `auth` aparece fora de `users`, ou a ordem não é auditoria < perfis < auth.users. O resumo final virou JSON (`sisveiculos.resumo`), montado no fim do bloco na ordem do DELETE e seguido das mantidas. O `select` final só o expande. |
| M4(b) | Nova lista `v_sem_fk` (`perfis`, `veiculos`, `configuracoes`, `ia_configuracoes` `.alterado_por`), checada no LD009 junto com as FKs. Em `perfis` só contam as linhas dos admins ativos. Se a coluna não existir, recusa com LD004. A mensagem LD009 mantém o texto anterior, acrescenta o remédio ("salve de novo a linha ... com um admin ativo") e só mostra contagens. |
| B1 | Primeira linha do resumo: `MODO` com `mantem usuarios ... / so admins ativos ...; auditoria apagada/preservada`. A ordem das linhas agora segue a ordem do DELETE (auditoria na 16ª). |
| B6 | Comentário no cabeçalho: as sequências/identities **não** são reiniciadas de propósito (marcador `max(auditoria.id)`); não acrescentar `RESTART IDENTITY`. |

**Preservado sem mudança:**
- A ordem do DELETE e o conteúdo dos arrays.
- Todos os códigos LD001 a LD009.
- A frase de confirmação e os sufixos `E AUDITORIA`/`E USUARIOS`.
- Os parâmetros e seus padrões.
- A âncora `-- >>> RELIGAR`.
- O relatório do ensaio (`v_rel`) e o JSON da auditoria.

## O que mudou nos testes (M5/B9)

- **Estáticos (rodam sem banco, prefixo `test_estatico_`):**
  - tamanhos e ordem das listas paralelas;
  - filhas antes das mães;
  - constantes do teste (`SEMPRE`, `CONTAS`, `POR_USUARIO`, `MANTIDAS`, `GATILHOS_DESLIGADOS`, `SEM_FK`) iguais às do script;
  - "21" do cabeçalho igual a 17 + 4;
  - nenhuma posição fixa nem tabela escrita à mão no resumo;
  - linha MODO e comentário B6 presentes;
  - LD001 a LD009, frase e âncora preservados;
  - padrões dos parâmetros.
- O `skipif` do módulo virou fixture autouse que pula só os testes de banco.
- **De banco (exigem banco descartável):**
  - LD009 com `saudacoes.criado_por`, `perfil_fotos.criada_por` e as 4 colunas `alterado_por`, com limpeza no `finally` (reativar a conta e regravar);
  - o remédio (regravar) libera a limpeza;
  - M1: matview em `public`, tabela/matview em `bi`, tabela em `privado`;
  - M2: quatro formas de quebrar as listas recusam com LD004;
  - resumo final com MODO e na ordem do DELETE;
  - inscrição de push revogada pelo logout sai no modo B, e `trg_push_inscricoes_logout`/`trg_perfis_limpa_marca_push_logout` seguem `'A'`;
  - `bi.vw_viagens`/`bi.vw_requisicoes` ficam com 0 linhas e o `looker_reader` só tem SELECT (pula se BI não existir).
- **Higiene (B9):**
  - `GATILHOS_TRUNCATE` fixo foi trocado por consulta (`trg\_%\_sem\_truncate`);
  - `finally` restaura o `tgenabled` original em vez de forçar `enable always`;
  - `popular()` regrava `alterado_por` órfãos deixados por testes anteriores, senão o modo B daria LD009 no banco de teste compartilhado.

## Validação

| Verificação | Resultado |
|---|---|
| `pytest supabase/tests/test_ops_limpeza.py` | 11 passaram (estáticos); 89 pulados |
| `pytest` em `supabase/tests` inteiro | 15 passaram; 1983 pulados |
| `ruff` (isolado, linha 120, E/F/W/I/B/UP/SIM/C4) | 9 avisos, todos já existentes (antes eram 10); nenhum novo |
| `black` | não aplicado: o arquivo já não seguia o black do backend antes da mudança (o CI só roda ruff/black em `backend/`); reformatar tudo poluiria o diff |

**Não foi possível validar:**
- **Testes SQL (89):** não rodaram. Não há banco descartável configurado (`TEST_DATABASE_URL`/`TEST_DATABASE_CONFIRM` ausentes e nenhum banco marcado `sisveiculos:descartavel`). O SQL novo **não foi executado em nenhum Postgres**: falta conferir sintaxe e comportamento num banco descartável antes do uso. Pontos que só o banco confirma:
  - o `union ... order by 1` do LD009;
  - os tipos do `union all` do resumo final;
  - se os gatilhos de `perfis`/`veiculos`/`configuracoes`/`ia_configuracoes` aceitam o UPDATE só de `alterado_por` feito por `_regravar_alterado_por` e `_apontar_para`;
  - se `trocar_foto_perfil_por` aceita a troca pelo admin de teste.
- **Produção:** o comportamento novo do modo B pode recusar com LD009 se `veiculos`, `configuracoes`, `ia_configuracoes` ou o perfil de um admin que fica tiverem `alterado_por` apontando para uma conta que será apagada. Isso é o esperado pela M4(b): o remédio é salvar de novo com um admin ativo. O guia (F3) precisa citar isso. Não consultei produção para saber se esse caso existe hoje.

## Deploy

Nenhum. Sem migration e sem `db push`. Também não precisa de `--build`, porque `supabase/ops` e `supabase/tests` não entram na imagem. O script é colado no SQL Editor.

## Diff do SQL (`supabase/ops/limpar_dados_de_teste.sql`)

O diff dos testes é grande (cerca de 400 linhas). Veja com `git diff -- supabase/tests/test_ops_limpeza.py`.

```diff
diff --git a/supabase/ops/limpar_dados_de_teste.sql b/supabase/ops/limpar_dados_de_teste.sql
index b0ec204..6d8c48e 100644
--- a/supabase/ops/limpar_dados_de_teste.sql
+++ b/supabase/ops/limpar_dados_de_teste.sql
@@ -25,6 +25,12 @@
 --       TODOS os convites. Admins ativos ficam com perfil, fotos, push e passkeys.
 --   SEMPRE MANTIDAS: veiculos (inclusive o km atual), configuracoes, ia_configuracoes, saudacoes.
 --   storage.*: o SQL so CONTA os arquivos por bucket; quem apaga e app.ops.limpar_storage (DEPOIS deste).
+--   FORA DE public: materialized view em public, ou tabela/materialized view nos schemas proprios bi e
+--     privado (hoje so views e funcoes), guardaria copia dos dados de teste: recusa (LD004). Os schemas
+--     do Supabase (auth, storage, cron, ...) nao entram nesta checagem.
+--   SEQUENCIAS/IDENTITIES (auditoria.id, ia_uso.id) NAO sao reiniciadas DE PROPOSITO: max(auditoria.id)
+--     e o marcador de "ha atualizacao" dos clientes (atualizacoes_versao); reiniciar repetiria um marcador
+--     antigo. Depois da limpeza os ids continuam acima de zero. Nao acrescente RESTART IDENTITY.
 --
 -- COMO APAGA (tudo em uma unica transacao: ou apaga tudo ou nao apaga nada)
 --   Desliga SOMENTE os gatilhos NOMEADOS que bloqueiam o DELETE das tabelas do modo escolhido e os
@@ -34,6 +40,10 @@
 --   requisicoes_arquivadas nao tem gatilho de DELETE (desarquivar e DELETE por desenho).
 --   No modo false, antes de apagar perfis confere se alguma linha que FICA (ex.: auditoria preservada,
 --   saudacoes, foto de admin) aponta para conta a apagar: se houver, recusa (LD009) sem apagar nada.
+--   Alem das FKs, confere as colunas alterado_por SEM FK de perfis (dos admins que ficam), veiculos,
+--   configuracoes e ia_configuracoes (lista v_sem_fk): remedio = salvar de novo a linha com um admin ativo.
+--   As posicoes nas listas abaixo sao CALCULADAS (array_position); listas de tamanhos diferentes ou fora
+--   da ordem das FKs (auditoria antes de perfis antes de auth.users) recusam (LD004).
 --   PRE-REQUISITO: todas as migrations aplicadas (db push), inclusive 20261127120000 (km_percorrido) e
 --   20261128120000/120100/120200 (telefone). Sem elas o script recusa (LD004).
 --
@@ -120,8 +130,16 @@ declare
                               'sempre', 'sempre', 'sempre', 'contas', 'contas', 'contas', 'contas',
                               'auditoria', 'contas', 'contas'];
   v_mantidas  text[] := array['veiculos', 'configuracoes', 'ia_configuracoes', 'saudacoes'];
-  v_n         constant int := 18;  -- tamanho dos arrays paralelos acima
-  i_perfis    constant int := 17;  -- posicao de perfis (checagem LD009 antes do DELETE dela)
+  -- Colunas de tabelas que FICAM que guardam uma conta SEM FK (conferidas no LD009, modo false).
+  -- Em perfis so contam as linhas dos admins ativos (as demais sao apagadas).
+  v_sem_fk    text[] := array['perfis.alterado_por', 'veiculos.alterado_por', 'configuracoes.alterado_por',
+                              'ia_configuracoes.alterado_por'];
+  -- Posicoes CALCULADAS no inicio (array_position), nunca escritas a mao.
+  v_n         int;                 -- tamanho dos arrays paralelos acima
+  i_perfis    int;                 -- posicao de perfis (checagem LD009 antes do DELETE dela)
+  i_aud       int;                 -- posicao de auditoria
+  i_users     int;                 -- posicao de auth.users
+  v_resumo    jsonb := '[]';       -- linhas do resumo final (montado aqui, so expandido la embaixo)
 
   v_ativa     boolean[] := '{}';   -- entra no modo escolhido?
   v_rel_oids  oid[] := '{}';
@@ -191,6 +209,25 @@ begin
   end if;
 
   -- ---- 2. Estrutura esperada -------------------------------------------------------------
+  -- Listas do proprio script: mesmo tamanho, sem repeticao, auth so em auth.users e na ordem das FKs.
+  -- Um indice que fique para tras daria resultado errado e silencioso: recusa antes de tudo.
+  v_n      := cardinality(v_tabelas);
+  i_perfis := array_position(v_tabelas, 'perfis');
+  i_aud    := array_position(v_tabelas, 'auditoria');
+  i_users  := array_position(v_tabelas, 'users');
+  if v_n < 3 or cardinality(v_esquemas) <> v_n or cardinality(v_gatilhos) <> v_n
+     or cardinality(v_filtros) <> v_n or cardinality(v_grupos) <> v_n
+     or (select count(distinct x) from unnest(v_tabelas) x) <> v_n
+     or i_perfis is null or i_aud is null or i_users is null
+     or v_esquemas[i_perfis] <> 'public' or v_esquemas[i_aud] <> 'public' or v_esquemas[i_users] <> 'auth'
+     or cardinality(array_positions(v_esquemas, 'public')) <> v_n - 1
+     or v_grupos[i_aud] <> 'auditoria' or v_grupos[i_perfis] <> 'contas' or v_grupos[i_users] <> 'contas'
+     or exists (select 1 from unnest(v_grupos) x where x not in ('sempre', 'auditoria', 'contas'))
+     or not (i_aud < i_perfis and i_perfis < i_users) then
+    raise exception 'ESTRUTURA INESPERADA: as listas paralelas do script (v_esquemas, v_tabelas, v_gatilhos, v_filtros, v_grupos) estao inconsistentes ou fora da ordem das FKs (auditoria antes de perfis antes de auth.users). Corrija o script. Nada foi apagado.'
+      using errcode = 'LD004';
+  end if;
+
   -- auth.users e sempre contada (relatorio dos dois modos): sem acesso ao schema auth, to_regclass
   -- falharia com erro generico; recusa antes com mensagem clara.
   if not exists (select 1 from pg_namespace where nspname = 'auth') then
@@ -219,16 +256,42 @@ begin
     end if;
   end loop;
 
-  -- Toda tabela de public precisa estar classificada (apagar/manter). Tabela nova => decidir antes.
-  select string_agg(c.relname, ', ' order by c.relname) into v_texto
+  -- Toda tabela (e materialized view) de public precisa estar classificada (apagar/manter). Tabela
+  -- nova => decidir antes. auth.users sai pelo esquema (v_esquemas), nao por posicao na lista.
+  select string_agg(c.relname || case when c.relkind = 'm' then ' (materialized view)' else '' end, ', '
+                    order by c.relname) into v_texto
     from pg_class c join pg_namespace s on s.oid = c.relnamespace
-   where s.nspname = 'public' and c.relkind in ('r', 'p') and not c.relispartition
-     and c.relname <> all (v_tabelas[1:v_n - 1] || v_mantidas);
+   where s.nspname = 'public' and c.relkind in ('r', 'p', 'm') and not c.relispartition
+     and (c.relkind = 'm'
+          or c.relname <> all (array(select v_tabelas[g] from generate_series(1, v_n) g
+                                      where v_esquemas[g] = 'public') || v_mantidas));
   if v_texto is not null then
     raise exception 'ESTRUTURA INESPERADA: tabela(s) de public nao classificada(s) nesta limpeza (%). Atualize o script antes. Nada foi apagado.', v_texto
       using errcode = 'LD004';
   end if;
 
+  -- Schemas proprios do projeto fora de public (bi: views do Looker; privado: funcoes) nao podem ter
+  -- tabela nem materialized view: seria copia dos dados de teste que esta limpeza nao apagaria.
+  select string_agg(s.nspname || '.' || c.relname
+                    || case when c.relkind = 'm' then ' (materialized view)' else ' (tabela)' end, ', '
+                    order by s.nspname, c.relname) into v_texto
+    from pg_class c join pg_namespace s on s.oid = c.relnamespace
+   where s.nspname in ('bi', 'privado') and c.relkind in ('r', 'p', 'm');
+  if v_texto is not null then
+    raise exception 'ESTRUTURA INESPERADA: ha tabela(s)/materialized view(s) fora de public nao classificada(s) nesta limpeza (%). Atualize o script antes. Nada foi apagado.', v_texto
+      using errcode = 'LD004';
+  end if;
+
+  -- Colunas sem FK conferidas no LD009 precisam existir (renomeada => atualizar v_sem_fk).
+  foreach v_texto in array v_sem_fk loop
+    if not exists (select 1 from pg_attribute a
+                    where a.attrelid = to_regclass('public.' || split_part(v_texto, '.', 1))
+                      and a.attname = split_part(v_texto, '.', 2) and not a.attisdropped) then
+      raise exception 'ESTRUTURA INESPERADA: a coluna public.% nao existe (lista v_sem_fk). Atualize o script antes. Nada foi apagado.', v_texto
+        using errcode = 'LD004';
+    end if;
+  end loop;
+
   -- Migrations que precisam estar aplicadas ANTES (marcas que cada uma deixa no banco):
   --   20261114120000 'localizacao_expurgada' em ck_auditoria_acao (e 'acao_administrativa', usada no registro);
   --   20261127120000 requisicoes.km_percorrido; 20261128120000 perfis.telefone + 'perfil_telefone_alterado';
@@ -364,7 +427,7 @@ begin
     execute format('select count(*) from public.%I', v_texto) into n;
     v_man_antes := v_man_antes || n;
   end loop;
-  v_aud_antes := v_antes[16];
+  v_aud_antes := v_antes[i_aud];
 
   -- Arquivos por bucket (so leitura; o SQL nao os apaga; so nome do bucket e contagem).
   begin
@@ -400,6 +463,13 @@ begin
           from pg_constraint k
           join pg_attribute a on a.attrelid = k.conrelid and a.attnum = k.conkey[1]
          where k.contype = 'f' and k.confrelid = 'public.perfis'::regclass
+        union
+        -- Colunas SEM FK (v_sem_fk): em perfis so as linhas dos admins ativos ficam.
+        select format('select count(*) from public.%I where %I is not null and not (%I = any ($1))%s',
+                      split_part(x, '.', 1), split_part(x, '.', 2), split_part(x, '.', 2),
+                      case when split_part(x, '.', 1) = 'perfis' then ' and id = any ($1)' else '' end)
+               || '|' || x
+          from unnest(v_sem_fk) x
          order by 1
       loop
         execute split_part(v_cond, '|', 1) into n using v_admins;
@@ -408,7 +478,7 @@ begin
         end if;
       end loop;
       if v_texto is not null then
-        raise exception 'RECUSADO: linhas que ficam apontam para contas que seriam apagadas (%). Com v_apagar_auditoria = false a auditoria preservada costuma causar isto: use true, ou mantenha os usuarios. Nada foi apagado.', v_texto
+        raise exception 'RECUSADO: linhas que ficam apontam para contas que seriam apagadas (%). Com v_apagar_auditoria = false a auditoria preservada costuma causar isto: use true, ou mantenha os usuarios. Em *.alterado_por: salve de novo a linha (veiculo, Configuracoes, IA ou perfil) com um admin ativo. Nada foi apagado.', v_texto
           using errcode = 'LD009';
       end if;
     end if;
@@ -521,7 +591,7 @@ begin
     v_rel := v_rel || v_mantidas[i] || '=' || v_man_antes[i] || case when i < array_length(v_mantidas, 1) then ', ' else '' end;
   end loop;
   v_rel := v_rel || E'\nCONTAS: ' || cardinality(v_admins) || ' admin(s) ativo(s) ficam sempre. Com v_manter_usuarios = false seriam apagadas '
-                 || v_alvo[v_n] || ' conta(s) do Auth (auth.users) e ' || v_alvo[i_perfis] || ' perfil(is); com true, nenhuma.'
+                 || v_alvo[i_users] || ' conta(s) do Auth (auth.users) e ' || v_alvo[i_perfis] || ' perfil(is); com true, nenhuma.'
                  || E'\nAuditoria depois da limpeza: '
                  || case when v_apagar_auditoria then '1 linha (o registro da limpeza)'
                          else (v_aud_antes + 1)::text || ' linhas (as ' || v_aud_antes || ' de antes + o registro da limpeza)' end
@@ -541,41 +611,50 @@ begin
       using errcode = 'LD001';
   end if;
 
-  -- Guarda as contagens apagadas para a consulta final (o Studio pode nao exibir NOTICE).
+  -- ---- 10. Resumo final montado AQUI (a consulta la embaixo so o expande; nao e lista paralela) -
+  -- Ordem = ordem do DELETE; depois as mantidas. Linhas = contagem atual, refeita agora.
+  v_resumo := jsonb_build_array(jsonb_build_object(
+    'o', 0, 'tabela', 'MODO', 'linhas', 0,
+    'situacao', case when v_manter_usuarios then 'mantem usuarios (v_manter_usuarios = true)'
+                     else 'so admins ativos (v_manter_usuarios = false)' end
+                || '; auditoria ' || case when v_apagar_auditoria then 'apagada' else 'preservada' end));
+  for i in 1 .. v_n loop
+    execute format('select count(*) from %I.%I', v_esquemas[i], v_tabelas[i]) into n;
+    v_resumo := v_resumo || jsonb_build_array(jsonb_build_object(
+      'o', i, 'tabela', v_nome[i], 'linhas', n,
+      'situacao', case when v_grupos[i] = 'sempre' then 'apagada'
+                       when v_grupos[i] = 'auditoria' then 'apagada se v_apagar_auditoria = true (resta o registro da limpeza)'
+                       when v_filtros[i] = '' then 'contas: todos apagados se v_manter_usuarios = false'
+                       when v_tabelas[i] in ('perfis', 'users') then 'contas: so admins ativos ficam se v_manter_usuarios = false'
+                       else 'contas: so as de admin ativo ficam se v_manter_usuarios = false' end));
+  end loop;
+  for i in 1 .. array_length(v_mantidas, 1) loop
+    execute format('select count(*) from public.%I', v_mantidas[i]) into n;
+    v_resumo := v_resumo || jsonb_build_array(jsonb_build_object(
+      'o', v_n + i, 'tabela', v_mantidas[i], 'linhas', n, 'situacao', 'mantida'));
+  end loop;
+
+  -- Guarda as contagens apagadas e o resumo para a consulta final (o Studio pode nao exibir NOTICE).
   perform set_config('sisveiculos.apagadas', v_json::text, true);
+  perform set_config('sisveiculos.resumo', v_resumo::text, true);
   raise notice E'LIMPEZA CONCLUIDA.\n%', v_rel;
 end
 $limpeza$;
 
--- Resumo FINAL (so aparece se o bloco acima terminou sem erro). Mostra as linhas que restaram e,
+-- Resumo FINAL (so aparece se o bloco acima terminou sem erro). Mostra o MODO, as linhas que restaram e,
 -- em apagadas_agora, quantas foram apagadas nesta execucao (vazio = nao entrou no modo). COPIE/FOTOGRAFE.
-select r.tabela, r.linhas, a.j ->> r.tabela as apagadas_agora, r.situacao
+-- As linhas vem do JSON montado no fim do bloco (sisveiculos.resumo, na ordem do DELETE): nao ha lista
+-- de tabelas a manter em sincronia aqui. auth.users e o lacre sao contados/lidos de novo direto.
+select r.tabela,
+       case when r.tabela = 'auth.users' then (select count(*) from auth.users) else r.linhas end as linhas,
+       a.j ->> r.tabela as apagadas_agora, r.situacao
 from (
-  select 1 as o, 'checklist_fotos' as tabela, count(*) as linhas, 'apagada' as situacao from public.checklist_fotos
-  union all select 2, 'checklists', count(*), 'apagada' from public.checklists
-  union all select 3, 'notificacoes', count(*), 'apagada' from public.notificacoes
-  union all select 4, 'localizacoes_viagem', count(*), 'apagada' from public.localizacoes_viagem
-  union all select 5, 'requisicoes_arquivadas', count(*), 'apagada' from public.requisicoes_arquivadas
-  union all select 6, 'requisicoes', count(*), 'apagada' from public.requisicoes
-  union all select 7, 'acessos_login', count(*), 'apagada' from public.acessos_login
-  union all select 8, 'envios_email', count(*), 'apagada' from public.envios_email
-  union all select 9, 'ia_uso', count(*), 'apagada' from public.ia_uso
-  union all select 10, 'desafios_webauthn', count(*), 'apagada' from public.desafios_webauthn
-  union all select 11, 'reautenticacoes_webauthn', count(*), 'apagada' from public.reautenticacoes_webauthn
-  union all select 12, 'auditoria', count(*), 'apagada se v_apagar_auditoria = true (resta o registro da limpeza)' from public.auditoria
-  union all select 13, 'convites', count(*), 'contas: todos apagados se v_manter_usuarios = false' from public.convites
-  union all select 14, 'perfil_fotos', count(*), 'contas: so as de admin ativo ficam se v_manter_usuarios = false' from public.perfil_fotos
-  union all select 15, 'push_inscricoes', count(*), 'contas: so as de admin ativo ficam se v_manter_usuarios = false' from public.push_inscricoes
-  union all select 16, 'credenciais_webauthn', count(*), 'contas: so as de admin ativo ficam se v_manter_usuarios = false' from public.credenciais_webauthn
-  union all select 17, 'perfis', count(*), 'contas: so admins ativos ficam se v_manter_usuarios = false' from public.perfis
-  union all select 18, 'auth.users', count(*), 'contas: so admins ativos ficam se v_manter_usuarios = false' from auth.users
-  union all select 19, 'veiculos', count(*), 'mantida' from public.veiculos
-  union all select 20, 'configuracoes', count(*), 'mantida' from public.configuracoes
-  union all select 21, 'ia_configuracoes', count(*), 'mantida' from public.ia_configuracoes
-  union all select 22, 'saudacoes', count(*), 'mantida' from public.saudacoes
-  union all select 23, 'LACRE do banco', 0, coalesce(nullif(shobj_description(
+  select x.o, x.tabela, x.linhas, x.situacao
+    from jsonb_to_recordset(coalesce(nullif(current_setting('sisveiculos.resumo', true), '')::jsonb, '[]'))
+         as x(o int, tabela text, linhas bigint, situacao text)
+  union all select 1000, 'LACRE do banco', 0, coalesce(nullif(shobj_description(
       (select oid from pg_database where datname = current_database()), 'pg_database'), ''), '(sem lacre)')
-  union all select 24, 'Comentario anterior (so se lacrou agora)', 0,
+  union all select 1001, 'Comentario anterior (so se lacrou agora)', 0,
       coalesce(nullif(current_setting('sisveiculos.comentario_anterior', true), ''), '-')
 ) r
 cross join (select nullif(current_setting('sisveiculos.apagadas', true), '')::jsonb as j) a
```
