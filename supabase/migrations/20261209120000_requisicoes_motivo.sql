-- Migration: motivo da negativa e do cancelamento (public.requisicoes.motivo).
-- Nova migration; nao edita as anteriores. Idempotente. Depende de 20261119120100 (requisicoes_validar
-- vigente; nenhuma migration posterior a redefine) e de 20261201120000 (privado.dados_colunas vigente).
--
-- Motivo (contrato): POST /api/requisicoes/<id>/negar e /cancelar passam a exigir {"motivo": string}
-- (obrigatorio, aparado, ate 500 caracteres, quebra de linha permitida). A API devolve "motivo": string|null.
-- A OBRIGATORIEDADE e do Flask: aqui o banco so garante a coerencia (ha negadas/canceladas antigas sem motivo).
--
-- 1. Coluna motivo text NULL (sem default, sem reescrever a tabela, sem tocar nas linhas existentes).
-- 2. CHECK ck_requisicoes_motivo: nulo, ou (status negada/cancelada E ao menos um caractere nao branco E
--    ate 500 caracteres). Fora de negada/cancelada o motivo e sempre nulo; texto so com espacos/quebras e
--    recusado (23514). O limite vale sobre o valor gravado (o Flask grava ja aparado).
-- 3. Congelamento: NAO recria requisicoes_validar. A versao vigente (20261119120100) ja congela a linha
--    inteira em estados terminais comparando to_jsonb(new) - 'atualizado_em' com to_jsonb(old) (AG001), o
--    que inclui a coluna nova: o motivo so entra no mesmo UPDATE da transicao para negada/cancelada e depois
--    nao muda. Antes do estado terminal o CHECK obriga nulo. A autoverificacao confere esse trecho.
-- 4. Exportacao/importacao: privado.dados_colunas (copia fiel de 20261201120000) ganha 'motivo' em
--    requisicoes. exportar_dados e importar_dados derivam dela (dados_filtrar + jsonb_populate_record +
--    "insert ... select (v_rrec).*"), entao importar_dados NAO precisa mudar: o CHECK vale na importacao e
--    vira erro de linha "Valor viola a regra ck_requisicoes_motivo." (dados_mensagem_erro, 23514).
-- Auditoria: requisicoes_auditar grava so status (e km em em_uso/concluida); o texto livre do motivo NAO
-- vai para auditoria (LGPD). RLS/grants: nao mudam (requisicoes segue sem acesso de anon/authenticated;
-- service_role tem grant de tabela). Fuso: sem colunas de data/hora novas.

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Coluna
-- ---------------------------------------------------------------------------
alter table public.requisicoes
  add column if not exists motivo text;

comment on column public.requisicoes.motivo is
  'Motivo informado ao negar ou cancelar (texto livre, ate 500 caracteres, quebra de linha permitida). Obrigatorio pelo backend nas novas negativas/cancelamentos; nulo nas linhas antigas e nos demais status. Imutavel apos o estado terminal. Nao vai para auditoria.';

-- ---------------------------------------------------------------------------
-- 2. CHECK de coerencia
-- ---------------------------------------------------------------------------
alter table public.requisicoes
  drop constraint if exists ck_requisicoes_motivo;
alter table public.requisicoes
  add constraint ck_requisicoes_motivo
  check (
    motivo is null
    or (status in ('negada', 'cancelada')
        and motivo ~ '[^[:space:]]'
        and char_length(motivo) <= 500)
  );

-- ---------------------------------------------------------------------------
-- 3. privado.dados_colunas (copia fiel de 20261201120000 + motivo em requisicoes)
-- ---------------------------------------------------------------------------
-- Fonte unica das colunas que trafegam no arquivo. Fora da lista (de proposito): transporte (alterado_por,
-- motorista_alterado_por), mfa/passkeys/notificacao_push/relatorio_* e id/atualizado_em de configuracoes.
create or replace function privado.dados_colunas(p_tabela text)
returns text[]
language sql
immutable
set search_path = ''
as $$
  select case p_tabela
    when 'veiculos' then array['id', 'descricao', 'placa', 'ativo', 'codigo_publico', 'criado_em', 'atualizado_em']
    when 'requisicoes' then array[
      'id', 'usuario_id', 'nome_solicitante', 'unidade', 'hora_saida', 'trajeto', 'observacao', 'veiculo_id',
      'status', 'autorizado_por', 'autorizado_em', 'saida_real_em', 'chegada_real_em', 'saida_registrada_por',
      'chegada_registrada_por', 'cancelada_por', 'cancelada_em', 'km_saida', 'km_chegada', 'motorista_id',
      'motivo', 'criado_em', 'atualizado_em']
    when 'checklists' then array[
      'id', 'requisicao_id', 'momento', 'combustivel', 'avarias', 'descricao_avarias', 'registrado_por',
      'registrado_em']
    when 'localizacoes_viagem' then array[
      'id', 'requisicao_id', 'momento', 'latitude', 'longitude', 'precisao_m', 'registrado_por', 'registrado_em']
    when 'configuracoes' then array[
      'quilometragem', 'abastecimento_manutencao', 'checklist', 'notificacao_email_criticos', 'motorista',
      'motorista_registra', 'motorista_localizacao', 'vigilante_km', 'autorizador_decide_propria',
      'autorizador_km', 'indicador_conectividade', 'feedback_tatil', 'leitor_qr_veiculos', 'voz_campos',
      'motorista_km']
  end;
$$;

revoke all on function privado.dados_colunas(text) from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 4. Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v_def text;
  v_col text;
begin
  -- Coluna: text, nula, sem default
  if not exists (select 1 from information_schema.columns
                  where table_schema = 'public' and table_name = 'requisicoes'
                    and column_name = 'motivo' and data_type = 'text'
                    and is_nullable = 'YES' and column_default is null) then
    raise exception 'requisicoes.motivo deve ser text nulo sem default.';
  end if;

  -- CHECK validado e com as tres regras
  select pg_get_constraintdef(k.oid) into v_def
    from pg_constraint k
   where k.conrelid = 'public.requisicoes'::regclass and k.conname = 'ck_requisicoes_motivo'
     and k.contype = 'c' and k.convalidated;
  if v_def is null or position('negada' in v_def) = 0 or position('cancelada' in v_def) = 0
     or position('500' in v_def) = 0 or position('[:space:]' in v_def) = 0 then
    raise exception 'ck_requisicoes_motivo ausente, nao validado ou incompleto.';
  end if;
  if exists (select 1 from public.requisicoes
              where motivo is not null and status not in ('negada', 'cancelada')) then
    raise exception 'requisicoes com motivo fora de negada/cancelada.';
  end if;

  -- Congelamento em estado terminal ja coberto por requisicoes_validar (linha inteira via to_jsonb)
  v_def := pg_get_functiondef('public.requisicoes_validar()'::regprocedure);
  if position('(to_jsonb(new) - ''atualizado_em'') is distinct from (to_jsonb(old) - ''atualizado_em'')' in v_def) = 0
     or position('''negada'', ''cancelada'', ''concluida''' in v_def) = 0 then
    raise exception 'requisicoes_validar nao congela mais a linha inteira em estado terminal; motivo ficaria mutavel.';
  end if;
  if not exists (select 1 from pg_trigger where tgrelid = 'public.requisicoes'::regclass
                  and tgname = 'trg_requisicoes_validar' and tgenabled <> 'D' and not tgisinternal) then
    raise exception 'trg_requisicoes_validar ausente ou desabilitado.';
  end if;

  -- Auditoria sem o texto livre
  v_def := pg_get_functiondef('public.requisicoes_auditar()'::regprocedure);
  if position('motivo' in v_def) > 0 then
    raise exception 'requisicoes_auditar nao deve gravar o motivo (texto livre) na auditoria.';
  end if;

  -- RLS e grants inalterados (deny-by-default para a API)
  if not exists (select 1 from pg_class where oid = 'public.requisicoes'::regclass and relrowsecurity) then
    raise exception 'RLS desligado em public.requisicoes.';
  end if;
  foreach v_col in array array['anon', 'authenticated'] loop
    if has_column_privilege(v_col, 'public.requisicoes', 'motivo', 'select')
       or has_column_privilege(v_col, 'public.requisicoes', 'motivo', 'update') then
      raise exception 'requisicoes.motivo acessivel por %.', v_col;
    end if;
  end loop;

  -- Exportacao/importacao
  if not ('motivo' = any (privado.dados_colunas('requisicoes'))) then
    raise exception 'privado.dados_colunas(requisicoes) sem motivo.';
  end if;
  if not ('motorista_km' = any (privado.dados_colunas('configuracoes'))) then
    raise exception 'privado.dados_colunas(configuracoes) perdeu motorista_km (copia infiel).';
  end if;
  if 'alterado_por' = any (privado.dados_colunas('requisicoes'))
     or 'motorista_alterado_por' = any (privado.dados_colunas('requisicoes'))
     or 'mfa' = any (privado.dados_colunas('configuracoes'))
     or 'passkeys' = any (privado.dados_colunas('configuracoes'))
     or 'notificacao_push' = any (privado.dados_colunas('configuracoes')) then
    raise exception 'privado.dados_colunas exporta coluna de transporte ou flag de seguranca (regressao).';
  end if;
  if has_function_privilege('anon', 'privado.dados_colunas(text)'::regprocedure, 'execute')
     or has_function_privilege('authenticated', 'privado.dados_colunas(text)'::regprocedure, 'execute')
     or has_function_privilege('service_role', 'privado.dados_colunas(text)'::regprocedure, 'execute') then
    raise exception 'privado.dados_colunas executavel pela API.';
  end if;
  v_def := pg_get_functiondef('public.importar_dados(jsonb, uuid, boolean)'::regprocedure);
  if position('privado.dados_colunas(''requisicoes'')' in v_def) = 0
     or position('select (v_rrec).*' in v_def) = 0 then
    raise exception 'importar_dados nao deriva mais as colunas de requisicoes de dados_colunas; revisar motivo.';
  end if;
end
$$;

notify pgrst, 'reload schema';
