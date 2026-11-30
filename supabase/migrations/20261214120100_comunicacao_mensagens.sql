-- Migration: "Comunicacao na requisicao", parte 2 de 4: mensagens, ocultacao e RPCs. Nova migration; nao edita
-- as anteriores. Idempotente. Depende de 20261214120000 (flag), 20261213120100 (37 acoes em ck_auditoria_acao)
-- e 20261111120100 (requisicoes.motorista_id e auditoria 'motorista_designado').
--
-- Motivo (decisoes do dono, 2026-11-29): conversa presa a requisicao, so entre os participantes e so enquanto
-- ela esta aberta. Tabelas proprias (nunca coluna em requisicoes, que vai inteira ao n8n). Texto e livre e pode
-- ter dado pessoal: nunca vai a auditoria, notificacao, n8n, IA, relatorios, calendario ou log.
--
-- Participantes (perfil ativo; vigilante sempre fora):
--   * solicitante dono e autorizador/admin: todas as mensagens;
--   * motorista designado ATUAL (role motorista, recurso motorista ligado): so a partir da designacao dele.
-- Corte do motorista: cada mensagem guarda o id da ultima linha 'motorista_designado' da requisicao no momento
-- do envio (designacao_auditoria_id). O motorista ve as mensagens com esse id >= o da designacao dele. Sem
-- comparar relogios: o envio trava a requisicao (FOR SHARE), que a designacao precisa atualizar, logo as duas
-- operacoes sao serializadas. Sem linha de designacao (dado importado) o motorista nao tem acesso.
-- Troca A -> B -> A: A ve apenas desde a ultima designacao.
--
-- Escrita so pelas RPCs; os gatilhos de INSERT reconferem todas as regras. Append-only (o expurgo de 12 meses
-- vem na parte 4). Ocultacao em tabela separada: a mensagem nao muda.
-- Erros: AG066 recurso desligado; AG067 requisicao/mensagem inexistente ou sem acesso; AG068 requisicao
-- encerrada; AG069 mensagem ja ocultada; AG002 quem oculta nao e admin ativo; 23514 texto invalido.
-- Envio NAO gera auditoria; ocultacao gera 'mensagem_ocultada' (sem texto).
-- RLS deny-by-default; nem o service_role le ou escreve direto (so RPC). Exportacao/importacao: FORA.
-- Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Tabelas
-- ---------------------------------------------------------------------------
create table if not exists public.mensagens_requisicao (
  id                      uuid primary key default gen_random_uuid(),
  requisicao_id           uuid not null references public.requisicoes (id) on delete restrict,
  autor_id                uuid not null references public.perfis (id) on delete restrict,
  texto                   text not null,
  enviada_em              timestamptz not null default now(),
  designacao_auditoria_id bigint,

  -- quebra de linha e a unica excecao entre os caracteres de controle
  constraint ck_mensagens_requisicao_texto check (
    char_length(texto) <= 500 and char_length(btrim(texto, ' ' || chr(10))) >= 1
    and replace(texto, chr(10), '') !~ '[[:cntrl:]]')
);

comment on table public.mensagens_requisicao is
  'Mensagens da requisicao (recurso opcional). Texto livre: nunca em auditoria, notificacao, log, n8n, IA, relatorios ou exportacao; guardado 12 meses. Append-only; acesso so por RPC.';
comment on column public.mensagens_requisicao.designacao_auditoria_id is
  'Id da ultima auditoria motorista_designado da requisicao no envio (corte de visibilidade do motorista). Sem FK.';

create index if not exists ix_mensagens_requisicao_requisicao
  on public.mensagens_requisicao (requisicao_id, enviada_em desc, id desc);
create index if not exists ix_mensagens_requisicao_autor on public.mensagens_requisicao (autor_id);
create index if not exists ix_mensagens_requisicao_enviada_em on public.mensagens_requisicao (enviada_em);

create table if not exists public.mensagens_ocultacoes (
  mensagem_id  uuid primary key references public.mensagens_requisicao (id) on delete restrict,
  ocultada_por uuid not null references public.perfis (id) on delete restrict,
  ocultada_em  timestamptz not null default now()
);

comment on table public.mensagens_ocultacoes is
  'Ocultacao de mensagem por admin (a mensagem nao muda). Append-only; acesso so por RPC.';

create index if not exists ix_mensagens_ocultacoes_ocultada_por on public.mensagens_ocultacoes (ocultada_por);

alter table public.mensagens_requisicao enable row level security;
alter table public.mensagens_ocultacoes enable row level security;

drop policy if exists mensagens_requisicao_sem_acesso_api on public.mensagens_requisicao;
create policy mensagens_requisicao_sem_acesso_api on public.mensagens_requisicao
  for all to anon, authenticated using (false) with check (false);
drop policy if exists mensagens_ocultacoes_sem_acesso_api on public.mensagens_ocultacoes;
create policy mensagens_ocultacoes_sem_acesso_api on public.mensagens_ocultacoes
  for all to anon, authenticated using (false) with check (false);

revoke all on table public.mensagens_requisicao from public, anon, authenticated, service_role;
revoke all on table public.mensagens_ocultacoes from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_requisicao_imutavel on public.mensagens_requisicao;
create trigger trg_mensagens_requisicao_imutavel
  before update or delete on public.mensagens_requisicao
  for each row execute function public.bloquear_alteracao();
alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_imutavel;

drop trigger if exists trg_mensagens_requisicao_sem_truncate on public.mensagens_requisicao;
create trigger trg_mensagens_requisicao_sem_truncate
  before truncate on public.mensagens_requisicao
  for each statement execute function public.bloquear_alteracao();
alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_sem_truncate;

drop trigger if exists trg_mensagens_ocultacoes_imutavel on public.mensagens_ocultacoes;
create trigger trg_mensagens_ocultacoes_imutavel
  before update or delete on public.mensagens_ocultacoes
  for each row execute function public.bloquear_alteracao();
alter table public.mensagens_ocultacoes enable always trigger trg_mensagens_ocultacoes_imutavel;

drop trigger if exists trg_mensagens_ocultacoes_sem_truncate on public.mensagens_ocultacoes;
create trigger trg_mensagens_ocultacoes_sem_truncate
  before truncate on public.mensagens_ocultacoes
  for each statement execute function public.bloquear_alteracao();
alter table public.mensagens_ocultacoes enable always trigger trg_mensagens_ocultacoes_sem_truncate;

-- ---------------------------------------------------------------------------
-- 2. Auditoria: duas acoes novas (preserva as 37 vigentes; recusa lista inesperada, inclusive pela quantidade)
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
    'trajeto_mapa_expurgado', 'viagem_avaliada', 'avaliacao_expurgada'
  ] loop
    if v_def is null or position('''' || v || '''' in v_def) = 0 then
      raise exception 'ck_auditoria_acao vigente sem o valor % (lista inesperada; revisar antes de recriar).', v;
    end if;
  end loop;

  select count(*) into v_n from regexp_matches(v_def, '''[^'']*''', 'g');
  v_esperado := case when position('''mensagem_ocultada''' in v_def) > 0 then 39 else 37 end;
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
    'viagem_avaliada', 'avaliacao_expurgada',
    'mensagem_ocultada', 'mensagem_expurgada'
  ));

-- ---------------------------------------------------------------------------
-- 3. Acesso do usuario a conversa de uma requisicao
-- ---------------------------------------------------------------------------
-- Devolve null = sem acesso; 0 = ve tudo; > 0 = motorista, ve designacao_auditoria_id >= valor.
create or replace function privado.mensagens_corte(p_requisicao uuid, p_usuario uuid)
returns bigint
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_role      text;
  v_dono      uuid;
  v_motorista uuid;
begin
  select p.role::text into v_role from public.perfis p where p.id = p_usuario and p.ativo;
  if v_role is null or v_role = 'vigilante' then
    return null;
  end if;
  select r.usuario_id, r.motorista_id into v_dono, v_motorista
    from public.requisicoes r where r.id = p_requisicao;
  if v_dono is null then
    return null;
  end if;
  if v_role in ('autorizador', 'admin') or v_dono = p_usuario then
    return 0;
  end if;
  if v_role = 'motorista' and v_motorista = p_usuario
     and exists (select 1 from public.configuracoes c where c.id and c.motorista) then
    return (select max(a.id) from public.auditoria a
             where a.tabela = 'requisicoes' and a.registro_id = p_requisicao
               and a.acao = 'motorista_designado' and a.para = p_usuario::text);
  end if;
  return null;
end;
$$;

revoke all on function privado.mensagens_corte(uuid, uuid) from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 4. Gatilhos de validacao e auditoria
-- ---------------------------------------------------------------------------
create or replace function public.mensagens_requisicao_validar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ligado boolean;
  v_status text;
begin
  select c.comunicacao_requisicao into v_ligado from public.configuracoes c where c.id;
  if not coalesce(v_ligado, false) then
    raise exception 'As mensagens da requisição estão desligadas em Configurações.' using errcode = 'AG066';
  end if;

  -- FOR SHARE: serializa com transicao de estado e com a designacao do motorista (UPDATE da linha). Os
  -- comandos seguintes enxergam o que foi confirmado antes de a trava ser obtida.
  select r.status::text into v_status
    from public.requisicoes r where r.id = new.requisicao_id for share;
  if v_status is null or privado.mensagens_corte(new.requisicao_id, new.autor_id) is null then
    raise exception 'Requisição não encontrada.' using errcode = 'AG067';
  end if;
  if v_status not in ('solicitada', 'autorizada', 'em_uso') then
    raise exception 'A requisição está encerrada: as mensagens ficam só para leitura.' using errcode = 'AG068';
  end if;
  if new.texto is null then
    raise exception 'Mensagem inválida.' using errcode = '23514';
  end if;

  new.designacao_auditoria_id := (
    select max(a.id) from public.auditoria a
     where a.tabela = 'requisicoes' and a.registro_id = new.requisicao_id and a.acao = 'motorista_designado');
  new.enviada_em := clock_timestamp();  -- carimbo do servidor
  return new;
end;
$$;

revoke all on function public.mensagens_requisicao_validar() from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_requisicao_validar on public.mensagens_requisicao;
create trigger trg_mensagens_requisicao_validar
  before insert on public.mensagens_requisicao
  for each row execute function public.mensagens_requisicao_validar();
alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_validar;

create or replace function public.mensagens_ocultacoes_validar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if not exists (select 1 from public.configuracoes c where c.id and c.comunicacao_requisicao) then
    raise exception 'As mensagens da requisição estão desligadas em Configurações.' using errcode = 'AG066';
  end if;
  perform privado.exigir_admin_ativo(new.ocultada_por);
  new.ocultada_em := clock_timestamp();
  return new;
end;
$$;

revoke all on function public.mensagens_ocultacoes_validar() from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_ocultacoes_validar on public.mensagens_ocultacoes;
create trigger trg_mensagens_ocultacoes_validar
  before insert on public.mensagens_ocultacoes
  for each row execute function public.mensagens_ocultacoes_validar();
alter table public.mensagens_ocultacoes enable always trigger trg_mensagens_ocultacoes_validar;

create or replace function public.mensagens_ocultacoes_auditar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
  select 'requisicoes', m.requisicao_id, 'mensagem_ocultada', new.ocultada_por, null, null,
         jsonb_build_object('recurso', 'comunicacao_requisicao', 'mensagem_id', m.id)
    from public.mensagens_requisicao m where m.id = new.mensagem_id;
  return null;
end;
$$;

revoke all on function public.mensagens_ocultacoes_auditar() from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_ocultacoes_auditoria on public.mensagens_ocultacoes;
create trigger trg_mensagens_ocultacoes_auditoria
  after insert on public.mensagens_ocultacoes
  for each row execute function public.mensagens_ocultacoes_auditar();
alter table public.mensagens_ocultacoes enable always trigger trg_mensagens_ocultacoes_auditoria;

-- ---------------------------------------------------------------------------
-- 5. RPCs (unico caminho da API)
-- ---------------------------------------------------------------------------
create or replace function public.enviar_mensagem(p_requisicao_id uuid, p_autor_id uuid, p_texto text)
returns jsonb
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_m public.mensagens_requisicao;
begin
  insert into public.mensagens_requisicao (requisicao_id, autor_id, texto)
  values (p_requisicao_id, p_autor_id, p_texto)
  returning * into v_m;
  return jsonb_build_object('id', v_m.id, 'requisicao_id', v_m.requisicao_id, 'autor_id', v_m.autor_id,
                            'texto', v_m.texto, 'enviada_em', v_m.enviada_em);
end;
$$;

-- As 200 mais recentes VISIVEIS ao usuario, em ordem crescente. Mensagem oculta vem sem texto (para todos).
create or replace function public.listar_mensagens(p_requisicao_id uuid, p_usuario_id uuid)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_corte bigint;
  v_res   jsonb;
begin
  if not exists (select 1 from public.configuracoes c where c.id and c.comunicacao_requisicao) then
    raise exception 'As mensagens da requisição estão desligadas em Configurações.' using errcode = 'AG066';
  end if;
  v_corte := privado.mensagens_corte(p_requisicao_id, p_usuario_id);
  if v_corte is null then
    raise exception 'Requisição não encontrada.' using errcode = 'AG067';
  end if;

  select coalesce(jsonb_agg(jsonb_build_object('id', q.id, 'autor_id', q.autor_id, 'texto', q.texto,
                                               'oculta', q.oculta, 'enviada_em', q.enviada_em)
                            order by q.enviada_em, q.id), '[]'::jsonb)
    into v_res
    from (select m.id, m.autor_id,
                 case when o.mensagem_id is null then m.texto end as texto,
                 o.mensagem_id is not null as oculta,
                 m.enviada_em
            from public.mensagens_requisicao m
            left join public.mensagens_ocultacoes o on o.mensagem_id = m.id
           where m.requisicao_id = p_requisicao_id
             and (v_corte = 0 or m.designacao_auditoria_id >= v_corte)
           order by m.enviada_em desc, m.id desc
           limit 200) q;
  return v_res;
end;
$$;

create or replace function public.ocultar_mensagem(p_mensagem_id uuid, p_admin_id uuid)
returns jsonb
language plpgsql
volatile
security definer
set search_path = ''
as $$
declare
  v_req uuid;
  v_n   integer;
begin
  if not exists (select 1 from public.configuracoes c where c.id and c.comunicacao_requisicao) then
    raise exception 'As mensagens da requisição estão desligadas em Configurações.' using errcode = 'AG066';
  end if;
  -- Antes de procurar a mensagem: quem nao e admin nao descobre se ela existe.
  perform privado.exigir_admin_ativo(p_admin_id);

  select m.requisicao_id into v_req from public.mensagens_requisicao m where m.id = p_mensagem_id;
  if v_req is null then
    raise exception 'Mensagem não encontrada.' using errcode = 'AG067';
  end if;

  insert into public.mensagens_ocultacoes (mensagem_id, ocultada_por)
  values (p_mensagem_id, p_admin_id)
  on conflict (mensagem_id) do nothing;
  get diagnostics v_n = row_count;
  if v_n = 0 then
    raise exception 'Esta mensagem já foi ocultada.' using errcode = 'AG069';
  end if;
  return jsonb_build_object('requisicao_id', v_req);
end;
$$;

comment on function public.enviar_mensagem(uuid, uuid, text) is
  'Envia mensagem em requisicao aberta; regras no gatilho de insercao. Somente service_role.';
comment on function public.listar_mensagens(uuid, uuid) is
  'Mensagens visiveis ao usuario (200 mais recentes, ordem crescente; oculta sem texto). Somente service_role.';
comment on function public.ocultar_mensagem(uuid, uuid) is
  'Admin ativo oculta uma mensagem (auditado, sem texto). Somente service_role.';

revoke all on function public.enviar_mensagem(uuid, uuid, text) from public, anon, authenticated;
revoke all on function public.listar_mensagens(uuid, uuid) from public, anon, authenticated;
revoke all on function public.ocultar_mensagem(uuid, uuid) from public, anon, authenticated;
grant execute on function public.enviar_mensagem(uuid, uuid, text) to service_role;
grant execute on function public.listar_mensagens(uuid, uuid) to service_role;
grant execute on function public.ocultar_mensagem(uuid, uuid) to service_role;

-- ---------------------------------------------------------------------------
-- 6. Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v     text;
  v_t   text;
  v_oid oid;
begin
  foreach v_t in array array['mensagens_requisicao', 'mensagens_ocultacoes'] loop
    if not (select relrowsecurity from pg_class where oid = ('public.' || v_t)::regclass) then
      raise exception 'RLS desligado em %.', v_t;
    end if;
    foreach v in array array['anon', 'authenticated', 'service_role'] loop
      if has_table_privilege(v, 'public.' || v_t, 'select, insert, update, delete, truncate') then
        raise exception '% com privilegio em %.', v, v_t;
      end if;
    end loop;
    foreach v in array array['imutavel', 'sem_truncate', 'validar'] loop
      if not exists (select 1 from pg_trigger where tgrelid = ('public.' || v_t)::regclass
                        and tgname = 'trg_' || v_t || '_' || v and tgenabled = 'A' and not tgisinternal) then
        raise exception 'Gatilho trg_%_% ausente ou nao esta em ENABLE ALWAYS.', v_t, v;
      end if;
    end loop;
  end loop;
  if not exists (select 1 from pg_trigger where tgrelid = 'public.mensagens_ocultacoes'::regclass
                    and tgname = 'trg_mensagens_ocultacoes_auditoria' and tgenabled = 'A') then
    raise exception 'Gatilho de auditoria da ocultacao ausente ou nao esta em ENABLE ALWAYS.';
  end if;

  foreach v in array array['public.enviar_mensagem(uuid, uuid, text)', 'public.listar_mensagens(uuid, uuid)',
                           'public.ocultar_mensagem(uuid, uuid)', 'public.mensagens_requisicao_validar()',
                           'public.mensagens_ocultacoes_validar()', 'public.mensagens_ocultacoes_auditar()',
                           'privado.mensagens_corte(uuid, uuid)'] loop
    v_oid := to_regprocedure(v);
    if v_oid is null
       or not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
       or has_function_privilege('anon', v_oid, 'execute')
       or has_function_privilege('authenticated', v_oid, 'execute') then
      raise exception 'Funcao % ausente, sem SECURITY DEFINER/search_path ou executavel pela API publica.', v;
    end if;
  end loop;
  foreach v in array array['public.enviar_mensagem(uuid, uuid, text)', 'public.listar_mensagens(uuid, uuid)',
                           'public.ocultar_mensagem(uuid, uuid)'] loop
    if not has_function_privilege('service_role', to_regprocedure(v), 'execute') then
      raise exception 'service_role sem EXECUTE em %.', v;
    end if;
  end loop;
end
$$;

notify pgrst, 'reload schema';
