-- Migration: RPC criar_requisicao_com_trajeto (Fase 3 do trajeto no mapa, parte 2 de 3). Nova migration; nao
-- edita as anteriores. Idempotente. Depende de 20261211120000 (requisicoes_trajetos).
--
-- Motivo: dois INSERTs separados pela API nao sao atomicos e deixariam uma requisicao sem trajeto ocupando o
-- veiculo (R5 de docs/fase0-mapa-trajeto.md). Aqui a requisicao e o trajeto nascem na mesma transacao.
--
-- Ordem: rele a flag (AG047 se desligada), insere em requisicoes (todos os gatilhos e o indice unico
-- ux_requisicoes_veiculo_aberta valem: 23505, AG002, AG011...), poe o marcador transacional
-- sisveiculos.registro_trajeto, insere o trajeto e apaga o marcador.
-- LGPD: o erro de CHECK/NOT NULL do Postgres traz a linha inteira no DETAIL ("Failing row contains ..."), com
-- coordenadas. Por isso o INSERT do trajeto troca esses erros por 22023 com mensagem fixa.
-- SECURITY DEFINER, search_path vazio, EXECUTE so service_role. p_usuario_id vem do JWT no backend, nunca do body.
-- Retorno: jsonb com a linha de requisicoes (nunca o trajeto).

set local lock_timeout = '5s';

create or replace function public.criar_requisicao_com_trajeto(
  p_usuario_id        uuid,
  p_nome_solicitante  text,
  p_unidade           public.unidade,
  p_hora_saida        timestamptz,
  p_trajeto           text,
  p_observacao        text,
  p_veiculo_id        uuid,
  p_origem_rotulo     text,
  p_origem_latitude   numeric,
  p_origem_longitude  numeric,
  p_destino_rotulo    text,
  p_destino_latitude  numeric,
  p_destino_longitude numeric,
  p_distancia_m       integer,
  p_duracao_s         integer,
  p_geometria         text,
  p_provedor          text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ligado boolean;
  v_req    public.requisicoes;
begin
  select trajeto_mapa into v_ligado from public.configuracoes where id;
  if not coalesce(v_ligado, false) then
    raise exception 'O trajeto no mapa está desligado em Configurações.' using errcode = 'AG047';
  end if;

  insert into public.requisicoes
    (usuario_id, nome_solicitante, unidade, hora_saida, trajeto, observacao, veiculo_id)
  values
    (p_usuario_id, p_nome_solicitante, p_unidade, p_hora_saida, p_trajeto, p_observacao, p_veiculo_id)
  returning * into v_req;

  perform set_config('sisveiculos.registro_trajeto', v_req.id::text, true);
  begin
    insert into public.requisicoes_trajetos
      (requisicao_id, origem_rotulo, origem_latitude, origem_longitude,
       destino_rotulo, destino_latitude, destino_longitude,
       distancia_m, duracao_s, geometria, provedor)
    values
      (v_req.id, p_origem_rotulo, p_origem_latitude, p_origem_longitude,
       p_destino_rotulo, p_destino_latitude, p_destino_longitude,
       p_distancia_m, p_duracao_s, p_geometria, p_provedor);
  exception
    when check_violation or not_null_violation or numeric_value_out_of_range then
      raise exception 'Dados do trajeto no mapa inválidos.' using errcode = '22023';
  end;
  perform set_config('sisveiculos.registro_trajeto', '', true);

  return to_jsonb(v_req);
end;
$$;

comment on function public.criar_requisicao_com_trajeto(
  uuid, text, public.unidade, timestamptz, text, text, uuid, text, numeric, numeric, text, numeric, numeric,
  integer, integer, text, text) is
  'Cria a requisicao e o trajeto no mapa na mesma transacao (AG047 com a flag desligada). EXECUTE so service_role.';

revoke all on function public.criar_requisicao_com_trajeto(
  uuid, text, public.unidade, timestamptz, text, text, uuid, text, numeric, numeric, text, numeric, numeric,
  integer, integer, text, text) from public, anon, authenticated;
grant execute on function public.criar_requisicao_com_trajeto(
  uuid, text, public.unidade, timestamptz, text, text, uuid, text, numeric, numeric, text, numeric, numeric,
  integer, integer, text, text) to service_role;

-- ---------------------------------------------------------------------------
-- Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v_oid oid;
  v_def text;
begin
  -- Uma unica versao: sobrecarga deixaria a chamada do PostgREST ambigua.
  if (select count(*) from pg_proc where pronamespace = 'public'::regnamespace
         and proname = 'criar_requisicao_com_trajeto') <> 1 then
    raise exception 'criar_requisicao_com_trajeto ausente ou sobrecarregada.';
  end if;
  select oid, pg_get_functiondef(oid) into v_oid, v_def from pg_proc
   where pronamespace = 'public'::regnamespace and proname = 'criar_requisicao_com_trajeto';
  if not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid) then
    raise exception 'criar_requisicao_com_trajeto sem SECURITY DEFINER/search_path vazio.';
  end if;
  if has_function_privilege('anon', v_oid, 'execute')
     or has_function_privilege('authenticated', v_oid, 'execute')
     or not has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'Grants de criar_requisicao_com_trajeto divergentes (so service_role executa).';
  end if;
  if position('AG047' in v_def) = 0 or position('sisveiculos.registro_trajeto' in v_def) = 0 then
    raise exception 'criar_requisicao_com_trajeto sem a flag (AG047) ou sem o marcador.';
  end if;
end
$$;

notify pgrst, 'reload schema';
