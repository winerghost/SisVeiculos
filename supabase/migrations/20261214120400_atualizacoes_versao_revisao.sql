-- Migration: correcoes da revisao de seguranca no marcador de atualizacao de tela (achados B2, B3 e B4). Nova
-- migration; nao edita as anteriores. Idempotente. Depende de 20261214120300.
--
-- atualizacoes_versao: copia fiel da versao de 20261214120300; unicas mudancas:
--   B2. motorista: 'viagem_avaliada' so conta no marcador de requisicoes quando ele e o solicitante (o marcador
--       revelava ao motorista que a viagem tinha sido avaliada).
--   B3. 'mensagem_ocultada' entra em c_ignorar_req: ocultar muda so o marcador 'mensagens'.
--   B4. marcador 'mensagens' da equipe: max(enviada_em) e max(ocultada_em), sem count nem join sobre todas as
--       mensagens. O expurgo (linhas antigas) nao altera os maximos.
-- Indice novo: mensagens_ocultacoes (ocultada_em). O de enviada_em ja existe (20261214120100).
-- Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

create index if not exists ix_mensagens_ocultacoes_ocultada_em
  on public.mensagens_ocultacoes (ocultada_em);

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
                                         'mensagem_expurgada', 'mensagem_ocultada'];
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
      select r.id, r.atualizado_em, r.usuario_id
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
          where a.tabela = 'requisicoes' and a.acao <> all (c_ignorar_req)
            -- O motorista nao sabe que a viagem dos outros foi avaliada (so a propria, como solicitante).
            and not (v_role = 'motorista' and a.acao = 'viagem_avaliada'
                     and v.usuario_id is distinct from p_usuario)),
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
      -- So os dois maximos (indices por enviada_em e ocultada_em): custo constante a cada consulta.
      v_msg := concat_ws(':',
        coalesce((select extract(epoch from max(m.enviada_em))::text from public.mensagens_requisicao m), '0'),
        coalesce((select extract(epoch from max(o.ocultada_em))::text from public.mensagens_ocultacoes o), '0'));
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

-- Autoverificacao
do $$
declare
  v     text;
  v_oid oid := to_regprocedure('public.atualizacoes_versao(uuid)');
  v_def text;
begin
  v_def := pg_get_functiondef(v_oid);
  foreach v in array array['''mensagem_ocultada''', '''mensagem_expurgada''', '''avaliacao_expurgada''',
                           '''trajeto_mapa_expurgado''', '''localizacao_expurgada''', '''mensagens''',
                           'and not (v_role = ''motorista'' and a.acao = ''viagem_avaliada''',
                           'max(o.ocultada_em))::text from public.mensagens_ocultacoes o',
                           'join public.veiculos ve on ve.id = r.veiculo_id and ve.ativo'] loop
    if position(v in v_def) = 0 then
      raise exception 'atualizacoes_versao sem % (regressao).', v;
    end if;
  end loop;
  if not (select prosecdef and provolatile = 's' and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'atualizacoes_versao com atributos ou grants divergentes.';
  end if;
  if to_regclass('public.ix_mensagens_ocultacoes_ocultada_em') is null
     or to_regclass('public.ix_mensagens_requisicao_enviada_em') is null then
    raise exception 'Indices do marcador de mensagens ausentes.';
  end if;
end
$$;

notify pgrst, 'reload schema';
