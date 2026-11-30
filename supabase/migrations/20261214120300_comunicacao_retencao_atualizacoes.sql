-- Migration: "Comunicacao na requisicao", parte 4 de 4: retencao de 12 meses das mensagens e marcador de
-- atualizacao de tela. Nova migration; nao edita as anteriores. Idempotente. Depende de 20261214120100 (tabelas
-- e acao 'mensagem_expurgada') e de 20261213120100 (versao vigente de atualizacoes_versao).
--
-- Motivo (LGPD, minimizacao): o texto e livre; mensagens com mais de 12 meses sao apagadas com a ocultacao.
-- Excecao autorizada pelo dono ao "sem DELETE fisico": so linhas vencidas e so pela funcao abaixo.
--
-- 1. Gatilhos *_imutavel passam a funcoes proprias: UPDATE sempre AG003; DELETE so com o marcador transacional
--    sisveiculos.expurgo_mensagens E mensagem com mais de 12 meses. TRUNCATE segue bloqueado.
-- 2. expurgar_mensagens() -> integer (mensagens apagadas): audita UMA linha por execucao (contagens e corte;
--    nunca texto nem ids). EXECUTE so service_role (o cron roda como o dono).
-- 3. atualizacoes_versao: copia fiel da versao de 20261213120100; mudancas: 'mensagem_expurgada' em
--    c_ignorar_req e chave nova 'mensagens' (marcador cru proprio; '0' com o recurso desligado, para vigilante
--    e para inativo), para a conversa atualizar sem recarregar as listas.
-- 4. pg_cron: job mensal 'expurgar-mensagens', dia 1, 03:47 UTC (00:47 em Brasilia), se a extensao existir.
-- Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Imutabilidade com excecao controlada
-- ---------------------------------------------------------------------------
create or replace function public.mensagens_requisicao_proteger()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'DELETE'
     and coalesce(current_setting('sisveiculos.expurgo_mensagens', true), '') = '1' then
    if old.enviada_em < now() - interval '12 months' then
      return old;
    end if;
  end if;
  raise exception 'Operação % proibida em %: mensagens só são removidas pelo expurgo de 12 meses.',
    tg_op, tg_table_name
    using errcode = 'AG003';
end;
$$;

create or replace function public.mensagens_ocultacoes_proteger()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if tg_op = 'DELETE'
     and coalesce(current_setting('sisveiculos.expurgo_mensagens', true), '') = '1' then
    if exists (select 1 from public.mensagens_requisicao m
                where m.id = old.mensagem_id and m.enviada_em < now() - interval '12 months') then
      return old;
    end if;
  end if;
  raise exception 'Operação % proibida em %: ocultações só saem com a mensagem, pelo expurgo de 12 meses.',
    tg_op, tg_table_name
    using errcode = 'AG003';
end;
$$;

revoke all on function public.mensagens_requisicao_proteger() from public, anon, authenticated, service_role;
revoke all on function public.mensagens_ocultacoes_proteger() from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_requisicao_imutavel on public.mensagens_requisicao;
create trigger trg_mensagens_requisicao_imutavel
  before update or delete on public.mensagens_requisicao
  for each row execute function public.mensagens_requisicao_proteger();
alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_imutavel;

drop trigger if exists trg_mensagens_ocultacoes_imutavel on public.mensagens_ocultacoes;
create trigger trg_mensagens_ocultacoes_imutavel
  before update or delete on public.mensagens_ocultacoes
  for each row execute function public.mensagens_ocultacoes_proteger();
alter table public.mensagens_ocultacoes enable always trigger trg_mensagens_ocultacoes_imutavel;

-- ---------------------------------------------------------------------------
-- 2. Expurgo
-- ---------------------------------------------------------------------------
create or replace function public.expurgar_mensagens()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_corte   timestamptz := now() - interval '12 months';
  v_n       integer;
  v_ocultas integer;
begin
  -- Trava as vencidas antes: uma ocultacao simultanea (FK) espera e nao quebra o DELETE das mensagens.
  perform 1 from public.mensagens_requisicao m where m.enviada_em < v_corte order by m.id for update;

  -- Variavel LOCAL: vale so nesta transacao e e desligada logo apos os DELETEs.
  perform set_config('sisveiculos.expurgo_mensagens', '1', true);
  delete from public.mensagens_ocultacoes o
   using public.mensagens_requisicao m
   where m.id = o.mensagem_id and m.enviada_em < v_corte;
  get diagnostics v_ocultas = row_count;
  delete from public.mensagens_requisicao where enviada_em < v_corte;
  get diagnostics v_n = row_count;
  perform set_config('sisveiculos.expurgo_mensagens', '', true);

  insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
  values ('requisicoes', null, 'mensagem_expurgada', null, null, null,
          jsonb_build_object('recurso', 'comunicacao_requisicao', 'mensagens', v_n, 'ocultacoes', v_ocultas,
                             'corte', to_char(v_corte at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')));
  return v_n;
end;
$$;

revoke all on function public.expurgar_mensagens() from public, anon, authenticated;
grant execute on function public.expurgar_mensagens() to service_role;

comment on function public.expurgar_mensagens() is
  'Apaga mensagens com mais de 12 meses e suas ocultacoes (LGPD), audita contagens e corte e devolve a contagem. Job mensal expurgar-mensagens, se houver pg_cron.';

-- ---------------------------------------------------------------------------
-- 3. atualizacoes_versao
-- ---------------------------------------------------------------------------
create or replace function public.atualizacoes_versao(p_usuario uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_role        text;
  v_ativo       boolean;
  v_staff       boolean;
  v_aud_req     bigint;
  v_upd_req     timestamptz;
  v_ck_qtd      bigint;
  v_ck_max      timestamptz;
  v_arq         text;
  v_req         text;
  v_not         text;
  v_nao_lidas   bigint;
  v_vei         text;
  v_cfg         text;
  v_usu         text;
  v_msg         text := '0';
  -- Acoes de requisicoes que NAO mudam o que a tela mostra (leitura) ou nao tem registro.
  c_ignorar_req constant text[] := array['localizacao_lida', 'localizacao_expurgada', 'acao_administrativa',
                                         'acesso_negado', 'relatorio_gerado', 'relatorio_enviado',
                                         'trajeto_mapa_expurgado', 'avaliacao_expurgada',
                                         'mensagem_expurgada'];
  c_ignorar_usu constant text[] := array['passkey_autenticada', 'passkey_falha', 'passkey_desafio_invalido',
                                         'passkey_regressao_contador', 'acesso_negado'];
begin
  select p.role::text, p.ativo into v_role, v_ativo from public.perfis p where p.id = p_usuario;
  if p_usuario is null or v_role is null or not v_ativo then
    return jsonb_build_object('requisicoes', '0', 'notificacoes', '0', 'veiculos', '0',
                              'configuracoes', '0', 'usuarios', null, 'nao_lidas', 0, 'mensagens', '0');
  end if;
  v_staff := v_role in ('autorizador', 'admin');

  -- -- requisicoes ---------------------------------------------------------------
  if v_staff then
    select max(a.id) into v_aud_req
      from public.auditoria a
     where a.tabela in ('requisicoes', 'checklists') and a.acao <> all (c_ignorar_req);
    select max(r.atualizado_em) into v_upd_req from public.requisicoes r;
    select count(*), max(ck.registrado_em) into v_ck_qtd, v_ck_max from public.checklists ck;
  else
    -- Requisicoes visiveis ao perfil, no estado atual.
    with visiveis as (
      select r.id, r.atualizado_em
        from public.requisicoes r
       where r.usuario_id = p_usuario
          or (v_role = 'motorista' and r.motorista_id = p_usuario)
          or (v_role = 'vigilante' and (r.status::text in ('autorizada', 'em_uso')
                                        or r.saida_registrada_por = p_usuario
                                        or r.chegada_registrada_por = p_usuario))
    )
    select
      greatest(
        (select max(a.id) from public.auditoria a join visiveis v on v.id = a.registro_id
          where a.tabela = 'requisicoes' and a.acao <> all (c_ignorar_req)),
        (select max(a.id) from public.auditoria a join public.checklists ck on ck.id = a.registro_id
           join visiveis v on v.id = ck.requisicao_id
          where a.tabela = 'checklists'),
        -- Motorista: entrou ou saiu da viagem (a removida deixa de ser visivel, mas a lista muda).
        (select max(a.id) from public.auditoria a
          where v_role = 'motorista' and a.tabela = 'requisicoes' and a.acao = 'motorista_designado'
            and (a.de = p_usuario::text or a.para = p_usuario::text)),
        -- Vigilante: entrada/saida de autorizada/em_uso em qualquer requisicao (e o que ele enxerga).
        (select max(a.id) from public.auditoria a
          where v_role = 'vigilante' and a.tabela = 'requisicoes' and a.acao = 'transicao'
            and (a.de in ('autorizada', 'em_uso') or a.para in ('autorizada', 'em_uso')))
      ),
      (select max(v.atualizado_em) from visiveis v),
      (select count(*) from public.checklists ck join visiveis v on v.id = ck.requisicao_id),
      (select max(ck.registrado_em) from public.checklists ck join visiveis v on v.id = ck.requisicao_id)
    into v_aud_req, v_upd_req, v_ck_qtd, v_ck_max;
  end if;

  select md5(coalesce(string_agg(ra.requisicao_id::text, ',' order by ra.requisicao_id), ''))
    into v_arq
    from public.requisicoes_arquivadas ra
   where ra.usuario_id = p_usuario;

  v_req := concat_ws(':', coalesce(v_aud_req, 0), coalesce(extract(epoch from v_upd_req)::text, '0'),
                     coalesce(v_ck_qtd, 0), coalesce(extract(epoch from v_ck_max)::text, '0'), v_arq);

  -- -- notificacoes (so as do proprio usuario) -----------------------------------
  select concat_ws(':', count(*), count(*) filter (where n.lida_em is null),
                   coalesce(extract(epoch from max(n.criada_em))::text, '0'),
                   coalesce(extract(epoch from max(n.lida_em))::text, '0')),
         count(*) filter (where n.lida_em is null)
    into v_not, v_nao_lidas
    from public.notificacoes n
   where n.usuario_id = p_usuario;

  -- -- veiculos e configuracoes (o mesmo para todos os perfis) ---------------------
  -- veiculos: cadastro (auditoria + atualizado_em) e ocupacao (conjunto de veiculos com requisicao aberta).
  select concat_ws(':',
           coalesce((select max(a.id) from public.auditoria a where a.tabela = 'veiculos'), 0),
           coalesce((select extract(epoch from max(ve.atualizado_em))::text from public.veiculos ve), '0'),
           -- Sem cast no status: casa com o indice unico parcial ux_requisicoes_veiculo_aberta (uma aberta
           -- por veiculo, entao sem distinct). So veiculos ativos, os mesmos que GET /api/veiculos lista.
           (select md5(coalesce(string_agg(r.veiculo_id::text, ',' order by r.veiculo_id), ''))
              from public.requisicoes r
              join public.veiculos ve on ve.id = r.veiculo_id and ve.ativo
             where r.status in ('solicitada', 'autorizada', 'em_uso')))
    into v_vei;
  select concat_ws(':',
           coalesce((select max(a.id) from public.auditoria a
                      where a.tabela = 'configuracoes' and a.acao <> 'dados_exportados'), 0),
           coalesce((select extract(epoch from max(cf.atualizado_em))::text from public.configuracoes cf), '0'))
    into v_cfg;

  -- -- usuarios (so admin) ---------------------------------------------------------
  if v_role = 'admin' then
    select concat_ws(':',
             coalesce((select max(a.id) from public.auditoria a
                        where a.tabela in ('perfis', 'convites', 'perfil_fotos')
                          and a.acao <> all (c_ignorar_usu)
                          and not (a.acao = 'acao_administrativa'
                                   and a.detalhes ->> 'recurso' = 'acessos')), 0),
             coalesce((select extract(epoch from max(p.atualizado_em))::text from public.perfis p), '0'),
             (select concat_ws('/', count(*),
                               coalesce(extract(epoch from max(cv.criado_em))::text, '0'),
                               coalesce(extract(epoch from max(cv.usado_em))::text, '0'),
                               coalesce(extract(epoch from max(cv.revogado_em))::text, '0'),
                               coalesce(extract(epoch from max(cv.expira_em))::text, '0'))
                from public.convites cv),
             (select concat_ws('/', count(*),
                               coalesce(extract(epoch from max(pf.criado_em))::text, '0'),
                               coalesce(extract(epoch from max(pf.removida_em))::text, '0'))
                from public.perfil_fotos pf))
      into v_usu;
  end if;

  -- -- mensagens (recurso opcional; vigilante fora) --------------------------------
  if v_role <> 'vigilante'
     and exists (select 1 from public.configuracoes c where c.id and c.comunicacao_requisicao) then
    if v_staff then
      select concat_ws(':', count(*), coalesce(extract(epoch from max(m.enviada_em))::text, '0'),
                       count(o.mensagem_id), coalesce(extract(epoch from max(o.ocultada_em))::text, '0'))
        into v_msg
        from public.mensagens_requisicao m
        left join public.mensagens_ocultacoes o on o.mensagem_id = m.id;
    else
      select concat_ws(':', count(*), coalesce(extract(epoch from max(m.enviada_em))::text, '0'),
                       count(o.mensagem_id), coalesce(extract(epoch from max(o.ocultada_em))::text, '0'))
        into v_msg
        from public.requisicoes r
        join public.mensagens_requisicao m on m.requisicao_id = r.id
        left join public.mensagens_ocultacoes o on o.mensagem_id = m.id
       where r.usuario_id = p_usuario
          or (v_role = 'motorista' and r.motorista_id = p_usuario);
    end if;
  end if;

  return jsonb_build_object('requisicoes', v_req, 'notificacoes', v_not, 'veiculos', v_vei,
                            'configuracoes', v_cfg, 'usuarios', v_usu, 'nao_lidas', v_nao_lidas,
                            'mensagens', v_msg);
end;
$$;

revoke all on function public.atualizacoes_versao(uuid) from public, anon, authenticated;
grant execute on function public.atualizacoes_versao(uuid) to service_role;

-- ---------------------------------------------------------------------------
-- 4. Agendamento CONDICIONAL (nunca falha a migration; mesmo nome atualiza o job)
-- ---------------------------------------------------------------------------
do $$
begin
  if exists (select 1 from pg_extension where extname = 'pg_cron') then
    begin
      perform cron.schedule('expurgar-mensagens', '47 3 1 * *', 'select public.expurgar_mensagens()');
    exception when others then
      raise notice 'pg_cron presente, mas o agendamento do expurgo de mensagens falhou; agende manualmente.';
    end;
  else
    raise notice 'pg_cron ausente: expurgo de mensagens nao agendado.';
  end if;
end
$$;

-- ---------------------------------------------------------------------------
-- 5. Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v     text;
  v_oid oid;
  v_def text;
begin
  foreach v in array array['mensagens_requisicao', 'mensagens_ocultacoes'] loop
    if not exists (select 1 from pg_trigger
                    where tgrelid = ('public.' || v)::regclass and tgname = 'trg_' || v || '_imutavel'
                      and tgenabled = 'A' and not tgisinternal
                      and tgfoid = to_regprocedure('public.' || v || '_proteger()')) then
      raise exception 'trg_%_imutavel ausente, nao ALWAYS ou com funcao errada.', v;
    end if;
    if not exists (select 1 from pg_trigger where tgrelid = ('public.' || v)::regclass
                      and tgname = 'trg_' || v || '_sem_truncate' and tgenabled = 'A') then
      raise exception 'trg_%_sem_truncate ausente ou nao ALWAYS.', v;
    end if;
    if has_table_privilege('service_role', 'public.' || v, 'insert, update, delete, truncate') then
      raise exception 'service_role nao pode ter escrita direta em %.', v;
    end if;
    v_oid := to_regprocedure('public.' || v || '_proteger()');
    if has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
       or has_function_privilege('service_role', v_oid, 'execute') then
      raise exception '%_proteger() executavel pela API.', v;
    end if;
  end loop;

  v_oid := to_regprocedure('public.expurgar_mensagens()');
  if v_oid is null
     or not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'expurgar_mensagens() sem SECURITY DEFINER/search_path vazio ou com grants errados.';
  end if;

  v_oid := to_regprocedure('public.atualizacoes_versao(uuid)');
  v_def := pg_get_functiondef(v_oid);
  foreach v in array array['mensagem_expurgada', 'avaliacao_expurgada', 'trajeto_mapa_expurgado',
                           'localizacao_expurgada', 'mensagens'] loop
    if position('''' || v || '''' in v_def) = 0 then
      raise exception 'atualizacoes_versao sem % (regressao).', v;
    end if;
  end loop;
  if position('join public.veiculos ve on ve.id = r.veiculo_id and ve.ativo' in v_def) = 0 then
    raise exception 'atualizacoes_versao com regra anterior perdida (regressao).';
  end if;
  if not (select prosecdef and provolatile = 's' and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'atualizacoes_versao com atributos ou grants divergentes.';
  end if;
end
$$;

notify pgrst, 'reload schema';
