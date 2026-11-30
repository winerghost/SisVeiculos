-- Migration: retencao de 12 meses do COMENTARIO da avaliacao da viagem (decisao do dono, 2026-11-29). Nova
-- migration; nao edita as anteriores. Idempotente. Depende de 20261213120000 (tabela e 36 acoes em
-- ck_auditoria_acao) e de 20261211120200 (versao vigente de atualizacoes_versao).
--
-- Motivo (LGPD, minimizacao): o comentario e texto livre e pode citar pessoas. Apos 12 meses vira NULL; a nota
-- e a linha ficam (a media nao muda). Nada e apagado.
--
-- 1. trg_avaliacoes_viagem_imutavel passa a usar avaliacoes_viagem_proteger(): a unica escrita aceita e o UPDATE
--    com o marcador transacional sisveiculos.expurgo_avaliacoes, em linha com mais de 12 meses, que so troca o
--    comentario por NULL. Todo o resto segue AG003 (DELETE e TRUNCATE inclusive).
-- 2. expurgar_comentarios_avaliacao() -> integer: anula, audita UMA linha por execucao (contagem e corte; nunca
--    texto, nota nem ids) e devolve a contagem. EXECUTE so service_role (o cron roda como o dono).
-- 3. ck_auditoria_acao: acao nova 'avaliacao_expurgada' (37 acoes).
-- 4. atualizacoes_versao: copia fiel da versao de 20261211120200; unica mudanca: 'avaliacao_expurgada' entra em
--    c_ignorar_req (o expurgo nao muda o que a lista mostra).
-- 5. pg_cron: job mensal 'expurgar-comentarios-avaliacao', dia 1, 03:43 UTC (00:43 em Brasilia), se a extensao
--    existir; a migration nunca falha por causa do agendamento.
-- Deploy: so banco (db push). Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Imutabilidade com excecao controlada
-- ---------------------------------------------------------------------------
create or replace function public.avaliacoes_viagem_proteger()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  -- IF aninhado: OLD/NEW so sao comparados no UPDATE.
  if tg_op = 'UPDATE'
     and coalesce(current_setting('sisveiculos.expurgo_avaliacoes', true), '') = '1' then
    if old.registrada_em < now() - interval '12 months'
       and old.comentario is not null
       and new.comentario is null
       -- nada alem do comentario muda (vale tambem para colunas futuras)
       and (to_jsonb(new) - 'comentario') = (to_jsonb(old) - 'comentario') then
      return new;
    end if;
  end if;
  raise exception 'Operação % proibida em %: só o comentário com mais de 12 meses é removido, pelo expurgo.',
    tg_op, tg_table_name
    using errcode = 'AG003';
end;
$$;

revoke all on function public.avaliacoes_viagem_proteger() from public, anon, authenticated, service_role;

drop trigger if exists trg_avaliacoes_viagem_imutavel on public.avaliacoes_viagem;
create trigger trg_avaliacoes_viagem_imutavel
  before update or delete on public.avaliacoes_viagem
  for each row execute function public.avaliacoes_viagem_proteger();
alter table public.avaliacoes_viagem enable always trigger trg_avaliacoes_viagem_imutavel;

comment on table public.avaliacoes_viagem is
  'Avaliacao da viagem pelo solicitante (recurso opcional). Comentario e texto livre: nunca em log, n8n, IA, relatorios, calendario ou push; guardado 12 meses (a nota fica). Append-only; escrita pela RPC avaliar_viagem e pelo expurgo.';

-- ---------------------------------------------------------------------------
-- 2. Expurgo
-- ---------------------------------------------------------------------------
create or replace function public.expurgar_comentarios_avaliacao()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_corte timestamptz := now() - interval '12 months';
  v_n     integer;
begin
  -- Variavel LOCAL: vale so nesta transacao e e desligada logo apos o UPDATE.
  perform set_config('sisveiculos.expurgo_avaliacoes', '1', true);
  update public.avaliacoes_viagem set comentario = null
   where registrada_em < v_corte and comentario is not null;
  get diagnostics v_n = row_count;
  perform set_config('sisveiculos.expurgo_avaliacoes', '', true);

  insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
  values ('requisicoes', null, 'avaliacao_expurgada', null, null, null,
          jsonb_build_object('recurso', 'avaliacao_viagem', 'comentarios', v_n,
                             'corte', to_char(v_corte at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')));
  return v_n;
end;
$$;

revoke all on function public.expurgar_comentarios_avaliacao() from public, anon, authenticated;
grant execute on function public.expurgar_comentarios_avaliacao() to service_role;

comment on function public.expurgar_comentarios_avaliacao() is
  'Anula o comentario de avaliacoes_viagem com mais de 12 meses (LGPD), audita contagem e corte e devolve a contagem. Job mensal expurgar-comentarios-avaliacao, se houver pg_cron.';

-- ---------------------------------------------------------------------------
-- 3. Auditoria: uma acao nova (preserva as 36 vigentes; recusa lista inesperada, inclusive pela quantidade)
-- ---------------------------------------------------------------------------
do $$
declare
  v_def      text;
  v          text;
  v_n        integer;
  v_esperado integer;
begin
  select pg_get_constraintdef(oid) into v_def from pg_constraint
   where conrelid = 'public.auditoria'::regclass and conname = 'ck_auditoria_acao';
  foreach v in array array[
    'criada', 'transicao', 'convite_criado', 'convite_usado', 'convite_revogado', 'perfil_criado',
    'perfil_alterado', 'perfil_unidade_alterada', 'admin_semeado', 'configuracao_alterada',
    'veiculo_criado', 'veiculo_alterado', 'acao_administrativa', 'acesso_negado',
    'checklist_registrado', 'foto_perfil_alterada', 'foto_perfil_removida', 'relatorio_gerado',
    'relatorio_enviado', 'motorista_designado', 'localizacao_registrada', 'localizacao_lida',
    'localizacao_expurgada', 'saudacao_excluida', 'passkey_cadastrada', 'passkey_revogada',
    'passkey_autenticada', 'passkey_falha', 'passkey_regressao_contador', 'passkey_desafio_invalido',
    'dados_exportados', 'dados_importados', 'perfil_telefone_alterado', 'trajeto_mapa_registrado',
    'trajeto_mapa_expurgado', 'viagem_avaliada'
  ] loop
    if v_def is null or position('''' || v || '''' in v_def) = 0 then
      raise exception 'ck_auditoria_acao vigente sem o valor % (lista inesperada; revisar antes de recriar).', v;
    end if;
  end loop;

  select count(*) into v_n from regexp_matches(v_def, '''[^'']*''', 'g');
  v_esperado := case when position('''avaliacao_expurgada''' in v_def) > 0 then 37 else 36 end;
  if v_n <> v_esperado then
    raise exception 'ck_auditoria_acao vigente com % valores, esperados % (lista inesperada; revisar antes de recriar).',
      v_n, v_esperado;
  end if;
end
$$;

alter table public.auditoria drop constraint if exists ck_auditoria_acao;
alter table public.auditoria
  add constraint ck_auditoria_acao check (acao in (
    'criada', 'transicao',
    'convite_criado', 'convite_usado', 'convite_revogado',
    'perfil_criado', 'perfil_alterado', 'perfil_unidade_alterada', 'admin_semeado',
    'configuracao_alterada',
    'veiculo_criado', 'veiculo_alterado',
    'acao_administrativa', 'acesso_negado',
    'checklist_registrado',
    'foto_perfil_alterada', 'foto_perfil_removida',
    'relatorio_gerado', 'relatorio_enviado',
    'motorista_designado',
    'localizacao_registrada',
    'localizacao_lida',
    'localizacao_expurgada',
    'saudacao_excluida',
    'passkey_cadastrada', 'passkey_revogada', 'passkey_autenticada',
    'passkey_falha', 'passkey_regressao_contador', 'passkey_desafio_invalido',
    'dados_exportados', 'dados_importados',
    'perfil_telefone_alterado',
    'trajeto_mapa_registrado', 'trajeto_mapa_expurgado',
    'viagem_avaliada', 'avaliacao_expurgada'
  ));

-- ---------------------------------------------------------------------------
-- 4. atualizacoes_versao (unica mudanca: c_ignorar_req)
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
  -- Acoes de requisicoes que NAO mudam o que a tela mostra (leitura) ou nao tem registro.
  c_ignorar_req constant text[] := array['localizacao_lida', 'localizacao_expurgada', 'acao_administrativa',
                                         'acesso_negado', 'relatorio_gerado', 'relatorio_enviado',
                                         'trajeto_mapa_expurgado', 'avaliacao_expurgada'];
  c_ignorar_usu constant text[] := array['passkey_autenticada', 'passkey_falha', 'passkey_desafio_invalido',
                                         'passkey_regressao_contador', 'acesso_negado'];
begin
  select p.role::text, p.ativo into v_role, v_ativo from public.perfis p where p.id = p_usuario;
  if p_usuario is null or v_role is null or not v_ativo then
    return jsonb_build_object('requisicoes', '0', 'notificacoes', '0', 'veiculos', '0',
                              'configuracoes', '0', 'usuarios', null, 'nao_lidas', 0);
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

  return jsonb_build_object('requisicoes', v_req, 'notificacoes', v_not, 'veiculos', v_vei,
                            'configuracoes', v_cfg, 'usuarios', v_usu, 'nao_lidas', v_nao_lidas);
end;
$$;

revoke all on function public.atualizacoes_versao(uuid) from public, anon, authenticated;
grant execute on function public.atualizacoes_versao(uuid) to service_role;

-- ---------------------------------------------------------------------------
-- 5. Agendamento CONDICIONAL (nunca falha a migration; mesmo nome atualiza o job)
-- ---------------------------------------------------------------------------
do $$
begin
  if exists (select 1 from pg_extension where extname = 'pg_cron') then
    begin
      perform cron.schedule('expurgar-comentarios-avaliacao', '43 3 1 * *',
                            'select public.expurgar_comentarios_avaliacao()');
    exception when others then
      raise notice 'pg_cron presente, mas o agendamento do expurgo de comentarios falhou; agende manualmente.';
    end;
  else
    raise notice 'pg_cron ausente: expurgo de comentarios de avaliacao nao agendado.';
  end if;
end
$$;

-- ---------------------------------------------------------------------------
-- 6. Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v_oid oid;
  v_def text;
begin
  if not exists (select 1 from pg_trigger
                  where tgrelid = 'public.avaliacoes_viagem'::regclass
                    and tgname = 'trg_avaliacoes_viagem_imutavel' and tgenabled = 'A' and not tgisinternal
                    and tgfoid = to_regprocedure('public.avaliacoes_viagem_proteger()')) then
    raise exception 'trg_avaliacoes_viagem_imutavel ausente, nao ALWAYS ou com funcao errada.';
  end if;
  if not exists (select 1 from pg_trigger where tgrelid = 'public.avaliacoes_viagem'::regclass
                    and tgname = 'trg_avaliacoes_viagem_sem_truncate' and tgenabled = 'A') then
    raise exception 'trg_avaliacoes_viagem_sem_truncate ausente ou nao ALWAYS.';
  end if;

  v_oid := to_regprocedure('public.avaliacoes_viagem_proteger()');
  if has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'avaliacoes_viagem_proteger() executavel pela API.';
  end if;

  v_oid := to_regprocedure('public.expurgar_comentarios_avaliacao()');
  if v_oid is null
     or not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'expurgar_comentarios_avaliacao() sem SECURITY DEFINER/search_path vazio ou com grants errados.';
  end if;
  if has_table_privilege('service_role', 'public.avaliacoes_viagem', 'insert, update, delete, truncate') then
    raise exception 'service_role nao pode ter escrita direta em avaliacoes_viagem.';
  end if;

  v_oid := to_regprocedure('public.atualizacoes_versao(uuid)');
  v_def := pg_get_functiondef(v_oid);
  if position('''avaliacao_expurgada''' in v_def) = 0 or position('''trajeto_mapa_expurgado''' in v_def) = 0
     or position('''localizacao_expurgada''' in v_def) = 0
     or position('join public.veiculos ve on ve.id = r.veiculo_id and ve.ativo' in v_def) = 0 then
    raise exception 'atualizacoes_versao sem a acao nova ou com regra anterior perdida (regressao).';
  end if;
  if not (select prosecdef and provolatile = 's' and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'atualizacoes_versao com atributos ou grants divergentes.';
  end if;
end
$$;

notify pgrst, 'reload schema';
