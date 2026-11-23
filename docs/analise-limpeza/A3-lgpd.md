# A3 — Segurança e LGPD da limpeza (saída do agente revisor-seguranca, transcrita do painel)


 ▐▛███▛█   Claude Code v2.1.330
▝▜██████▀  Opus 5.5 · Claude Pro
 ▝▝   ▝▝   @revisor-seguranca · D:\Perfil\Videos\school\veiculosAGU\SisVeiculos


❯ Contexto: leia CLAUDE.md e docs/limpeza-pre-lancamento.md. Tarefa SOMENTE ANALISE (nao edite nada fora de
  docs/analise-limpeza/). Escreva o relatorio em pt-BR, objetivo, com achados priorizados
  (Alto/Medio/Baixo), cada um com arquivo:linha e correcao proposta. Ao terminar, responda so com o caminho
  do relatorio. Foco: seguranca e LGPD da limpeza geral: riscos de apagar auth.users/perfis, FKs e
  cascades, gatilhos religados, RLS, schema bi e role looker_reader (as views BI do Looker expoem dado
  pessoal? o que a limpeza deve fazer com elas e com credenciais), lacre, trilha de auditoria, residuos de
  dado pessoal apos limpar (Storage, auditoria, webhook, push). Use mcp__supabase__* so em leitura.
  Relatorio: docs/analise-limpeza/A3-lgpd.md

  Searched for 2 patterns, read 3 files, ran 2 shell commands

● Contexto lido (runbook, SQL, Storage, migrations BI). Agora vou checar no banco, só em leitura, os
  advisors e os schemas.

  Searched for 2 patterns, read 1 file, called supabase 2 times, ran 1 shell command

● Não criei docs/analise-limpeza/A3-lgpd.md: nesta função de revisor eu não edito nem crio arquivos, e não
  tenho ferramenta de escrita. O relatório completo está abaixo, pronto para salvar nesse caminho. Não
  encontrei nenhum segredo nos arquivos revisados. No banco, só usei leitura (advisors e listagem de
  tabelas).

  ---

  A3 — Segurança e LGPD da limpeza geral (pré-lançamento)

  Escopo revisado: docs/limpeza-pre-lancamento.md, supabase/ops/limpar_dados_de_teste.sql,
  supabase/ops/lacrar_producao.sql, backend/app/ops/limpar_storage.py, 20261129120000_ops_banco_lacrado.sql,
  as 5 migrations bi_* (ainda sem commit), os advisors de segurança e os schemas auth/bi.

  Resumo: o SQL é sólido. Ele roda numa transação única, tem travas LD002–LD009, desliga só os gatilhos com
  nome, compara o estado dos gatilhos antes e depois, confere as FKs e mostra só contagens. Não desliga RLS.
  O único FK para auth.users é perfis.id (on delete restrict), e o resto de auth.* sai pelo cascade do
  próprio Auth. Os riscos que sobram estão fora do que o script alcança: o schema bi/Looker, o n8n, os
  backups e a trilha da própria limpeza.

  ALTO

  A1. As views BI mandam dados pessoais e texto livre a um terceiro (Looker Studio/Google) sem aprovação no
  CLAUDE.md
  - supabase/migrations/20261123140254_bi_vw_viagens_solicitante_trajeto.sql:37-38 (nome_solicitante,
    trajeto), 20261122001018_...:35,38 (nome do motorista via perfis) e 20261123143344_...:34-35.
  - As views usam security_invoker = false com dono postgres, então passam por cima do RLS. A lista de
    exceções LGPD do CLAUDE.md cobre o n8n (saída/chegada, contatos, resumo) e a imagem compartilhada, mas
    não BI/Looker. O trajeto é texto livre e pode trazer endereço ou nome de terceiros.
  - Correção: aprovação expressa do dono registrada no CLAUDE.md, com escopo e finalidade, nos moldes das
    outras exceções. Até lá:
    - tirar solicitante, trajeto e motorista da view, ou trocar por pseudônimo (left(md5(id||sal),8), como
      era o motorista_ref original);
    - registrar quem tem acesso aos relatórios do Looker e em que condições eles podem ser compartilhados.

  A2. A limpeza ignora o schema bi, o looker_reader e as cópias guardadas no Google
  - limpar_dados_de_teste.sql:222-230: só classifica public. docs/limpeza-pre-lancamento.md:37-62 não cita
    BI nem Looker.
  - As views esvaziam sozinhas, porque derivam de requisicoes. Mas o Looker Studio guarda cache, extrações
    ("Extract data"), PDFs e envios agendados com os 46 registros de teste (nomes, trajetos, placas). A
    senha do looker_reader também fica guardada no Google.
  - Se algum dia surgir uma tabela ou materialized view em bi, ela vai escapar da limpeza sem o LD004
    avisar.
  - Correção:
    - (a) No SQL: recusar (LD004) se existir em bi qualquer relkind in ('r','p','m'), ou classificar o que
      houver.
    - (b) No runbook, passo novo "BI":
      - antes da limpeza, alter role looker_reader nologin;
      - depois, atualizar os dados das fontes do Looker, apagar extrações, PDFs e agendamentos;
      - trocar a senha do looker_reader (fora do git) e religar login.
    - (c) Avisar o operador que o cache do Looker não é limpo pelo script.

  A3. O backup do passo 1 é um dump com todo o dado pessoal e credencial, sem regra de guarda nem de
  descarte
  - docs/limpeza-pre-lancamento.md:66-67 ("faça antes uma cópia (pg_dump/export do banco) e guarde-a").
  - O dump inclui auth.users (hashes de senha, e-mails), refresh_tokens, telefones, localizações e
    auditoria. Os backups e o PITR do Supabase também guardam o estado anterior durante a janela de
    retenção.
  - Correção: no runbook, exigir:
    - cifra (ex.: age/gpg) e guarda fora da VPS e do repositório;
    - acesso restrito;
    - descarte com data marcada (ex.: em D+30, depois de validar o lançamento), registrado em ata.
  - Documentar que os backups do Supabase de antes da limpeza seguem com dados até expirarem.

  MÉDIO

  M1. O n8n e os destinos dele ficam com os dados de teste
  - docs/limpeza-pre-lancamento.md (não existe passo para isso).
  - Saída e chegada enviam a linha inteira, e todo evento leva contatos (e-mail e telefone) e resumo. O n8n
    guarda isso no histórico de execuções, no static data de dedup por X-Evento-Id e nos destinos (mensagens
    de WhatsApp, planilhas). No modo A, as contas de teste "já são pessoas reais", então há e-mails e
    telefones reais ali.
  - Correção: passo no runbook para:
    - apagar as execuções do workflow SisVeiculo;
    - zerar o static data de dedup;
    - limpar os destinos;
    - conferir que a retenção de execuções está configurada (pendência já anotada na memória do projeto).

  M2. A limpeza não identifica quem a executou e o Storage não deixa trilha nenhuma
  - limpar_dados_de_teste.sql:483-486: grava ator_id nulo, sem responsável nem total do ensaio.
  - limpar_storage.py:271-286: não grava nada no banco.
  - É a única exceção ao "sem DELETE físico" e fica sem autoria.
  - Correção:
    - No SQL: parâmetro obrigatório v_responsavel (id do admin real, validado em v_admins), gravado em
      ator_id, mais v_confere_total, session_user e a versão (hash) do script em detalhes.
    - No Storage: gravar uma linha acao_administrativa / limpeza_storage só com contagens por bucket, via
      registrar_auditoria.
    - Alternativa sem mexer no schema: ata assinada anexada ao runbook.

  M3. Apagar a auditoria por padrão no modo A apaga o histórico de contas reais
  - limpar_dados_de_teste.sql:81 (v_apagar_auditoria := true) e docs/limpeza-pre-lancamento.md:55.
  - No modo A as contas ficam porque são pessoas reais, mas somem admin_semeado, perfil_criado, mudanças de
    role e de telefone. Isso contradiz "toda ação administrativa vai para auditoria".
  - Correção:
    - no modo A, padrão false; ou
    - um modo intermediário que apaga só a auditoria das tabelas operacionais (requisicoes, checklists,
      localizacoes_* etc.) e mantém tabela in ('perfis','convites','configuracoes','veiculos').

  M4. Modo A mantém sessões, convites e tokens de teste
  - docs/limpeza-pre-lancamento.md:23-28.
  - Hoje há 35 refresh_tokens, 13 sessions e 1 one_time_tokens pendente (traz e-mail). Os convites de teste
    ficam, com e-mail e telefone de quem foi convidado.
  - Correção:
    - mesmo no modo A, apagar os convites usados/expirados;
    - encerrar todas as sessões depois da limpeza (Admin API signOut global, ou delete from auth.sessions
      exceto a do operador);
    - documentar o token pendente.

  M5. Migrations BI aplicadas fora do pipeline, sem commit, com comentário desatualizado e BEGIN/COMMIT
  explícito
  - As 5 bi_* (??  no git status). Exemplo: 20261121235930_...:2 diz "JA APLICADA... apenas versiona".
  - 20261122001018_...:41: o comment on view diz "sem trajeto... solicitante". O CREATE OR REPLACE de
    20261123140254 mantém esse comentário, que agora está errado.
  - 20261123140254_...:7,49 e 20261123143344_...:5,49: BEGIN/COMMIT dentro de uma migration que o CLI já põe
    numa transação.
  - Os comentários de verificação ("esperado: 46 / 2110") vão parar de bater depois da limpeza.
  - Correção: nova migration (não editar as antigas) que atualiza o comment on view; nas próximas, tirar o
    BEGIN/COMMIT; versionar e aplicar só por db push.

  BAIXO

  B1. Brecha entre SQL e Storage com o backend no ar
  - docs/limpeza-pre-lancamento.md:135-150: o bucket checklists é esvaziado por inteiro com o backend
    religado. Um checklist criado nesse intervalo fica sem as fotos.
  - Correção: bloquear o uso nessa janela (ex.: manutenção no nginx ou recurso Checklist desligado), ou
    apagar só os objetos sem linha em checklist_fotos.

  B2. A conferência dos gatilhos só olha public
  - limpar_dados_de_teste.sql:355-361,435-441. Hoje não existe gatilho em auth.users (conferido nas
    migrations), então o risco atual é nulo.
  - Correção: incluir auth.users na conferência, para pegar gatilhos que apareçam no futuro.

  B3. O LD009 só considera FKs de uma coluna
  - limpar_dados_de_teste.sql:401 (conkey[1]).
  - Correção: recusar (LD004) se houver FK com mais de uma coluna apontando para perfis.

  B4. O lacre é verificado de dois jeitos
  - limpar_dados_de_teste.sql:165 ("começa com") e 20261129120000_ops_banco_lacrado.sql:26-28 ("contém").
  - Correção: usar "contém" nos dois lugares.

  B5. Revogar public do looker_reader não tira o que o pseudo-papel PUBLIC já concede
  - 20261121235930_...:81-84. O efeito hoje é mínimo, porque o RLS nega por padrão e a execução de funções
    já foi revogada de public (20261107121100:407).
  - Correção: documentar isso, ou criar uma checagem has_table_privilege('looker_reader', ...) = false para
    todas as tabelas de public.

  B6. Outros resíduos fora do banco
  - Logs do provedor SMTP (envios_email), logs de Auth e API da plataforma Supabase, inscrições de push em
    FCM/APNs (avisos genéricos).
  - Correção: registrar no runbook que isso expira pela retenção do provedor e não é apagado pelo script.

  B7. Advisors
  - Proteção contra senha vazada desligada (WARN):
    https://supabase.com/docs/guides/auth/password-security#password-strength-and-leaked-password-protection
  - 4 tabelas com RLS e sem policy (INFO). É esperado no deny-by-default:
    https://supabase.com/docs/guides/database/database-linter?lint=0008_rls_enabled_no_policy

  Deploy

  Esta análise não mudou nada, então não precisa de --build nem de db push. As correções propostas para o
  SQL e o runbook (supabase/ops, docs) também não pedem --build. A M5 pede uma migration nova via db push, e
  a mudança no Storage (M2) pede docker compose up -d --build.

✻ Cogitated for 2m 49s · done 2:10 PM

※ recap: Revisei a segurança e a LGPD da limpeza pré-lançamento; os principais riscos são as views BI do
  Looker com nomes e trajetos, o backup sem descarte e o n8n. Próximo passo: salvar o relatório em
  docs/analise-limpeza/A3-lgpd.md, pois não tenho permissão de escrita. (turn off recaps in /config)

❯ Voce nao tem Write. Imprima aqui no terminal o relatorio completo (achados priorizados, arquivo:linha,
  correcao), sem resumir.

● A3 — Segurança e LGPD da limpeza geral (pré-lançamento)

  Data: 2026-11-23
  Tipo: só análise. Nada foi editado. No banco, só leitura via MCP (get_advisors de segurança e list_tables
  de auth/bi).
  Segredos: nenhum encontrado nos arquivos revisados.

  Arquivos revisados:
  - CLAUDE.md
  - docs/limpeza-pre-lancamento.md
  - supabase/ops/limpar_dados_de_teste.sql
  - supabase/ops/lacrar_producao.sql
  - backend/app/ops/limpar_storage.py
  - supabase/migrations/20261129120000_ops_banco_lacrado.sql
  - supabase/migrations/20261121235930_bi_views_e_looker_reader.sql (sem commit)
  - supabase/migrations/20261122001018_bi_vw_viagens_motorista_nome_e_endurecimento.sql (sem commit)
  - supabase/migrations/20261122003423_bi_looker_reader_connection_limit.sql (sem commit)
  - supabase/migrations/20261123140254_bi_vw_viagens_solicitante_trajeto.sql (sem commit)
  - supabase/migrations/20261123143344_bi_vw_viagens_km_texto.sql (sem commit)
  - Busca por references auth.users, gatilhos on auth.users, realtime.send e net.http_ em
    supabase/migrations/

  0. Pontos positivos (contexto)

  - Transação única: o ensaio termina com raise (LD001) e desfaz tudo, inclusive o lacre e a linha de
    auditoria (limpar_dados_de_teste.sql:538-542).
  - Travas:
    - parâmetro nulo (:151-155);
    - lacre (:165-168);
    - frase com o ref e o modo (:170-176);
    - total do ensaio (:349-352);
    - sem admin ativo (:330-333);
    - estrutura inesperada (:196-230, :236-261);
    - FKs (:312-325);
    - linha mantida que aponta para conta apagada, LD009 (:394-414).
  - Gatilhos: só os gatilhos com nome são desligados (:383-387). Cada um é religado no modo original, A ou O
    (:426-432), e o estado dos gatilhos de public é comparado antes e depois (:355-361, :435-445). Os
    gatilhos *_sem_truncate e o expurgo não são tocados.
  - RLS: nunca é desligado.
  - Mensagens: mostram só contagens. O Storage não mostra caminho, URL nem segredo (limpar_storage.py:20,
    :236-237, :267-269, :363-366).
  - FKs para auth.users: só public.perfis.id (20261107120000_enums_e_perfis.sql:37, on delete restrict). O
    resto de auth.* (identities, sessions, refresh_tokens, mfa_*, one_time_tokens) sai pelo cascade do
    próprio Auth. Não há gatilho em auth.users nas migrations.
  - auth.audit_log_entries: tem 0 linhas, então não sobra trilha de Auth com e-mail ou IP dentro do banco.
  - ops_banco_lacrado(): SECURITY DEFINER, search_path='', só devolve booleano e só service_role executa. Os
    privilégios são conferidos dentro da própria migration (20261129120000_ops_banco_lacrado.sql:18-58).
  - Funções: execução revogada de public por padrão (20261107121100_correcoes_revisao_2.sql:407).

  ALTO

  A1. As views BI levam dados pessoais e texto livre a um terceiro (Looker Studio/Google) sem exceção LGPD
  aprovada no CLAUDE.md

  Onde:
  - supabase/migrations/20261122001018_bi_vw_viagens_motorista_nome_e_endurecimento.sql:35 (m.nome as
    motorista) e :38 (left join public.perfis m).
  - supabase/migrations/20261123140254_bi_vw_viagens_solicitante_trajeto.sql:37 (r.nome_solicitante as
    solicitante) e :38 (r.trajeto as trajeto).
  - supabase/migrations/20261123143344_bi_vw_viagens_km_texto.sql:34-35 (mantém solicitante e trajeto).
  - security_invoker = false com dono postgres, que passa por cima do RLS: 20261123140254_...:46 e
    20261123143344_...:46.

  Problema:
  - O CLAUDE.md (Segurança > LGPD) proíbe dado pessoal "em logs, n8n ou IA sem aprovação". As exceções
    aprovadas são o n8n (saída/chegada, contatos, resumo) e a imagem compartilhada gerada no aparelho. Não
    há exceção para BI/Looker.
  - trajeto é texto livre e pode trazer endereço, nome de órgão ou de terceiros.
  - O Looker Studio é um serviço do Google (operador externo). Os dados saem da infraestrutura do projeto e
    ficam guardados lá (cache, extrações).

  Correção:
  1. Registrar no CLAUDE.md a aprovação expressa do dono, com data, finalidade, colunas, quem acessa os
     relatórios e a política de compartilhamento no Looker, nos moldes das exceções de 2026-11-15/16/17.
  2. Até a aprovação, criar uma migration nova (nunca editar as antigas) que:
     - tira solicitante, trajeto e motorista de bi.vw_viagens, ou troca por pseudônimo
       (left(md5(motorista_id::text || '<sal fora do git>'), 8), como era o motorista_ref em
       20261121235930_...:41);
     - se o trajeto for indispensável, troca o texto livre por uma categoria derivada (ex.: município ou
       destino padronizado).
  3. Somar à REGRA PERMANENTE do webhook uma regra parecida para BI: toda coluna nova em bi.* passa por
     avaliação LGPD.

  A2. A limpeza ignora o schema bi, a role looker_reader e as cópias dos dados de teste no Looker

  Onde:
  - supabase/ops/limpar_dados_de_teste.sql:222-230: a classificação obrigatória (LD004) só olha public
    (s.nspname = 'public').
  - docs/limpeza-pre-lancamento.md:37-62: não cita bi, Looker nem looker_reader.
  - supabase/migrations/20261123140254_...:51-60: a verificação diz "esperado: 46" viagens e "2110" km. São
    os dados de teste de produção, hoje visíveis no Looker.

  Problema:
  1. As views esvaziam sozinhas porque derivam de public.requisicoes. Mas o Looker Studio guarda cache das
     fontes, extrações ("Extract data"), PDFs/agendamentos por e-mail e downloads já feitos. Tudo isso fica
     com nomes de solicitante e motorista, trajetos e placas dos testes depois da limpeza.
  2. A senha do looker_reader está guardada na fonte de dados do Google. A limpeza é o momento natural de
     girar essa credencial antes do uso real, e o runbook não prevê isso.
  3. Se surgir em bi uma tabela ou materialized view (ex.: agregado materializado para o Looker), a cópia
     escapa da limpeza sem o LD004 avisar, porque só public é classificado.

  Correção:
  1. No SQL, depois de :230, recusar (LD004) se houver em bi qualquer relação com relkind in ('r','p','m')
     (tabela, partição ou view materializada), ou incluir essas relações na classificação. Hoje só existem
     views (relkind 'v'), que podem passar.
  2. No runbook, novo passo "BI / Looker":
     - antes do passo 4: alter role looker_reader nologin; (o Looker para de ler na janela da limpeza);
     - depois do passo 9:
       - (a) no Looker Studio, atualizar os dados de cada fonte (Refresh fields/data);
       - (b) apagar extrações, PDFs e agendamentos de e-mail com dados de teste;
       - (c) trocar a senha do looker_reader pelo painel ou SQL Editor, sem gravar no git, em snippet ou no
         runbook, e atualizar a fonte no Looker;
       - (d) alter role looker_reader login;.
  3. Avisar no runbook (docs/limpeza-pre-lancamento.md:62, "Fora do escopo") que o cache e as cópias no
     Google não são apagados pelo script.
  4. Atualizar os comentários "esperado: 46 / 2110" (ver M5).

  A3. O backup do passo 1 tem todo o dado pessoal e credenciais, sem regra de cifra, guarda nem descarte

  Onde:
  - docs/limpeza-pre-lancamento.md:66-67: "Sem backup, faça antes uma cópia (pg_dump/export do banco) e
    guarde-a."

  Problema:
  - O dump inclui:
    - auth.users: e-mails, hashes de senha, metadados;
    - auth.refresh_tokens/sessions: tokens válidos (hoje 35 refresh tokens e 13 sessões);
    - perfis.telefone, convites (e-mail e telefone);
    - localizacoes_viagem (coordenadas);
    - auditoria, acessos_login (IP).
  - Um operador não técnico pode deixar esse arquivo em pasta pessoal, em nuvem pessoal ou na VPS.
  - Os backups diários e o PITR do Supabase também guardam o estado de antes da limpeza durante a janela de
    retenção. Isso não está documentado.

  Correção: no passo 1 do runbook, exigir:
  - (a) dump cifrado (ex.: age/gpg com chave do responsável), nunca em claro;
  - (b) guarda fora da VPS, fora do repositório e fora de nuvem pessoal, com acesso restrito;
  - (c) descarte com data marcada (ex.: D+30 depois do lançamento validado), registrado na ata da limpeza
    (ver M2);
  - (d) aviso de que os backups e o PITR do Supabase de antes da limpeza seguem com dados até expirarem e
    não podem ser restaurados depois do lançamento sem nova limpeza;
  - (e) se o dump for feito com --no-owner/schema auth, tratar o arquivo como segredo (tem tokens).

  MÉDIO

  M1. O n8n e os destinos dele ficam com os dados de teste (inclusive contatos reais no modo A)

  Onde:
  - docs/limpeza-pre-lancamento.md: não há passo para o n8n. O "Fora do escopo" (:62) também não o cita.
  - CLAUDE.md, Stack: saída e chegada enviam a linha inteira (select *), e todo evento de requisição leva
    contatos (e-mail e telefone) e resumo (nome, saída prevista, trajeto).

  Problema:
  - O n8n guarda por padrão o histórico de execuções com o payload inteiro. O nó "Verificar assinatura" faz
    dedup por X-Evento-Id, provavelmente em static data.
  - Os destinos (WhatsApp, planilhas, e-mail) ficam com as mensagens.
  - No modo A, as contas de teste "já são as pessoas reais", então há e-mails e telefones reais nesses
    registros.
  - A retenção do n8n consta como pendência na memória do projeto.

  Correção:
  - Novo passo no runbook, depois do passo 9:
    - (a) no n8n, apagar as execuções do workflow SisVeiculo de antes da data da limpeza;
    - (b) zerar o static data de dedup;
    - (c) limpar os destinos (mensagens e planilhas) com dados de teste;
    - (d) conferir que a retenção de execuções está ligada (EXECUTIONS_DATA_PRUNE/MAX_AGE ou o equivalente
      no plano do n8n).
  - Listar o n8n no "Fora do escopo" do script, com o aviso de que a limpeza ali é manual.

  M2. A limpeza não identifica quem executou e o Storage não deixa trilha

  Onde:
  - supabase/ops/limpar_dados_de_teste.sql:483-486: insert into public.auditoria (...) values ('perfis',
    null, 'acao_administrativa', null, 'limpeza_pre_lancamento', ...), com ator_id nulo. O detalhes não traz
    responsável, total do ensaio (v_confere_total) nem versão do script.
  - backend/app/ops/limpar_storage.py:271-286: depois de executar_plano, não grava nada no banco.

  Problema:
  - É a única exceção ao "sem DELETE físico / auditoria append-only" do CLAUDE.md e fica sem autoria.
  - A remoção de arquivos (fotos de pessoas) não deixa trilha nenhuma.

  Correção:
  1. No SQL:
     - parâmetro obrigatório v_responsavel uuid, validado contra v_admins (recusa LD003 se nulo ou se não
       for admin ativo), gravado em ator_id;
     - em detalhes: confere_total, session_user e um identificador de versão do script (constante c_versao).
     - O id de admin real já existe em perfis e não é dado pessoal novo.
  2. No Storage, só em --executar e só depois de remover: gravar uma linha
     acao_administrativa/limpeza_storage com contagens por bucket e o modo, via public.registrar_auditoria
     (já na whitelist de admin, 20261204120200_registrar_auditoria_whitelist_admin.sql), ou via RPC própria
     service_role.
  3. Alternativa sem mexer em código: ata assinada (data, modo, responsável, contagens) anexada ao runbook.

  M3. Apagar a auditoria por padrão no modo A apaga o histórico de contas que continuam ativas

  Onde:
  - supabase/ops/limpar_dados_de_teste.sql:81 (v_apagar_auditoria boolean := true).
  - docs/limpeza-pre-lancamento.md:55.

  Problema:
  - No modo A as contas ficam porque são pessoas reais. Mas somem admin_semeado, perfil_criado, as trocas de
    role e de ativo e perfil_telefone_alterado.
  - O CLAUDE.md diz "Toda ação administrativa vai para auditoria" e o backend garante sempre um admin ativo.
    Sem esse histórico não dá para mostrar como as contas reais ganharam seus papéis.

  Correção (escolher uma):
  - (a) modo A com padrão v_apagar_auditoria := false, mantendo true no modo B, onde o LD009 já obriga;
  - (b) modo seletivo: apagar só a auditoria de tabelas operacionais (requisicoes, checklists,
    checklist_fotos, localizacoes_viagem, notificacoes etc.) e manter tabela in
    ('perfis','convites','configuracoes','veiculos'). Ajustar a frase (:170-172), o total (:336-347) e a
    conferência (:487-492).

  M4. Modo A mantém sessões, tokens e convites de teste

  Onde:
  - docs/limpeza-pre-lancamento.md:23-28 (modo A: "Contas: Todas ficam", "Convites: Ficam").
  - Estado atual (leitura): auth.sessions 13, auth.refresh_tokens 35, auth.one_time_tokens 1 (convite ou
    recuperação pendente, com e-mail).

  Problema:
  - Aparelhos usados nos testes (de outras pessoas ou compartilhados) seguem logados depois do lançamento.
  - Os convites de teste guardam e-mail e telefone de convidados que talvez nunca virem usuários (coletar o
    mínimo).

  Correção:
  - No modo A, depois da limpeza:
    - (a) encerrar todas as sessões (Admin API sign-out global por usuário, ou, no mesmo bloco SQL, delete
      from auth.sessions, que leva os refresh_tokens pelo cascade);
    - (b) apagar os convites usados ou expirados (convites pendentes válidos podem ficar);
    - (c) documentar o one_time_tokens pendente.
  - Atualizar a tabela de modos do runbook.

  M5. Migrations BI aplicadas fora do pipeline, sem commit, com comentário desatualizado e transação
  explícita

  Onde:
  - git status: as 5 supabase/migrations/2026112*_bi_*.sql estão ?? (sem versionar).
  - 20261121235930_...:2, 20261122001018_...:3, 20261122003423_...:2: "JA APLICADA no banco... este arquivo
    apenas versiona". Foram aplicadas fora do supabase db push do pipeline, contra o CLAUDE.md, Deploy.
  - 20261122001018_...:41: comment on view bi.vw_viagens diz "sem trajeto, observacao, solicitante...". O
    CREATE OR REPLACE de 20261123140254 e 20261123143344 mantém esse comentário, que agora está errado: a
    view expõe solicitante e trajeto.
  - 20261123140254_...:7,49 e 20261123143344_...:5,49: BEGIN;/COMMIT; explícitos numa migration que o CLI já
    põe numa transação (aviso e risco de commit parcial).
  - 20261123140254_...:51-60 e 20261123143344_...:51: "esperado 46 / 2110" deixa de valer depois da limpeza.

  Correção:
  - Nova migration (não editar as antigas) com comment on view bi.vw_viagens is '...' que diga a verdade (ou
    alinhada com o A1).
  - Nas próximas migrations, sem BEGIN/COMMIT.
  - Versionar as 5 migrations e garantir que o histórico remoto (supabase_migrations.schema_migrations)
    tenha as mesmas versões, para o db push não divergir.
  - Aplicar só pelo pipeline.

  BAIXO

  B1. Brecha entre SQL e Storage com o backend no ar

  Onde: docs/limpeza-pre-lancamento.md:135-150. O backend é religado no passo 6 e o Storage roda nos passos
  7 e 8. limpar_storage.py:159-160 esvazia o bucket checklists por inteiro.

  Problema: um checklist com foto criado entre o passo 6 e o 8 fica com a linha em checklist_fotos e sem o
  arquivo.

  Correção:
  - Bloquear o uso nessa janela (página de manutenção no nginx, ou recurso Checklist desligado em
    Configurações e religado no fim);
  - ou, no Storage, apagar em checklists só os objetos sem linha em checklist_fotos, como já é feito em
    avatares (:161-171).

  B2. A conferência dos gatilhos só olha public

  Onde: supabase/ops/limpar_dados_de_teste.sql:355-361 e :435-441 (where s.nspname = 'public').

  Problema: hoje não há gatilho próprio em auth.users, então o risco atual é nulo. Um gatilho futuro em
  auth.users ficaria fora da conferência. O caso de gatilho de DELETE já é coberto em :299-307 quando o modo
  B está ativo.

  Correção: incluir auth.users (c.oid = 'auth.users'::regclass) na conferência de antes e depois.

  B3. O LD009 só considera FKs de uma coluna

  Onde: supabase/ops/limpar_dados_de_teste.sql:401 (a.attnum = k.conkey[1]).

  Problema: uma FK composta para perfis seria checada só pela primeira coluna.

  Correção: antes do laço, recusar (LD004) se houver pg_constraint com contype='f',
  confrelid='public.perfis'::regclass e cardinality(conkey) > 1.

  B4. O lacre é verificado de dois jeitos

  Onde:
  - supabase/ops/limpar_dados_de_teste.sql:165: like c_lacre || '%' ("começa com").
  - supabase/migrations/20261129120000_ops_banco_lacrado.sql:26-28: strpos(...) > 0 ("contém").

  Problema: um comentário como 'xyz sisveiculos:lacrado' bloqueia o Storage, mas não o SQL.

  Correção: no SQL, trocar por position(c_lacre in coalesce(v_comentario,'')) > 0, o mesmo critério mais
  restritivo.

  B5. Revogar public do looker_reader não tira o que o pseudo-papel PUBLIC concede

  Onde: supabase/migrations/20261121235930_bi_views_e_looker_reader.sql:81-84.

  Problema: revoke ... from looker_reader não remove o que vem de PUBLIC, como o USAGE no schema public no
  PG15+. O efeito hoje é mínimo: o RLS nega por padrão, as tabelas não têm grant para PUBLIC e a execução de
  funções foi revogada de public (20261107121100_correcoes_revisao_2.sql:407). Mesmo assim, o comentário da
  migration dá a ideia de isolamento total.

  Correção: em nova migration, um bloco do $$ que falha se has_table_privilege('looker_reader', c.oid,
  'select') for verdadeiro para qualquer tabela de public, ou has_function_privilege para funções SECURITY
  DEFINER de public/privado. Isso deixa a garantia testável.

  B6. Outros resíduos fora do banco que o script não alcança

  Onde: docs/limpeza-pre-lancamento.md:62 ("Fora do escopo").

  Problema: os destinatários de envios_email ficam nos logs do provedor SMTP. Os logs de Auth e API da
  plataforma Supabase guardam e-mail e IP pela retenção do plano. As inscrições de push ficam em
  FCM/APNs/Mozilla, só com avisos genéricos, sem dado da requisição.

  Correção: listar esses itens no "Fora do escopo", com a informação de que expiram pela retenção de cada
  provedor e não são apagados pelo script.

  B7. Advisors de segurança (leitura via MCP)

  1. Proteção contra senha vazada desligada (WARN): ligar no Auth antes do lançamento. https://supabase.com/
     docs/guides/auth/password-security#password-strength-and-leaked-password-protection
  2. RLS ligado e sem policy em credenciais_webauthn, desafios_webauthn, push_inscricoes e
     reautenticacoes_webauthn (INFO): é esperado no deny-by-default, porque o acesso é só pelo Flask com
     service_role. Não precisa de ação.
     https://supabase.com/docs/guides/database/database-linter?lint=0008_rls_enabled_no_policy

  Ordem sugerida

  1. Antes de qualquer limpeza: A3 (regra de backup), A2 (passo BI/Looker e trava de relkind em bi) e M1
     (passo n8n).
  2. Decisão do dono: A1 (aprovação LGPD do BI ou tirar as colunas) e M3 (auditoria no modo A).
  3. Ajustes no script e no runbook: M2, M4, B1, B2, B3, B4.
  4. Higiene: M5, B5, B6, B7.

  Deploy

  - Esta análise: não mudou nada. Não precisa de --build nem de db push.
  - Se as correções forem feitas:
    - supabase/ops/*.sql e docs/*: não pedem --build. Os scripts são colados no SQL Editor.
    - A1, M5, B5 (migrations novas): supabase db push pelo pipeline.
    - M2 (Storage), B1 (Storage): mudam backend/, então docker compose up -d --build.
    - A2 (giro da senha do looker_reader), M1 (n8n), A3 (backup): procedimentos manuais, sem deploy.

✻ Baked for 1m 15s · done 2:17 PM

──────────────────────────────────────────────────────────────────────────────────────── revisor-seguranca ─
❯ salve o relatorio em docs/analise-limpeza/A3-lgpd.md
────────────────────────────────────────────────────────────────────────────────────────────────────────────
  -- INSERT -- ⏵⏵ auto mode on (shift+tab to cycle) · ← 1 agent
