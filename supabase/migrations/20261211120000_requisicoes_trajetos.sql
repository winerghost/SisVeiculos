-- Migration: tabela requisicoes_trajetos (Fase 3 do trajeto no mapa, parte 1 de 3). Nova migration; nao edita
-- as anteriores. Idempotente. Depende de 20261210120000 (flag trajeto_mapa) e 20261128120000 (33 acoes em
-- ck_auditoria_acao).
--
-- Motivo: guardar, 1:1 com a requisicao, origem, destino, distancia, duracao e geometria do trajeto. Fica fora
-- de `requisicoes` porque o payload dela vai a varios perfis, BI e n8n; coordenadas e geometria nao podem ir.
--
-- Append-only: UPDATE, DELETE e TRUNCATE recusados (AG003, ENABLE ALWAYS). O expurgo de 12 meses (parte 3)
-- substitui o gatilho de imutabilidade; por isso ele so e criado aqui se ainda nao existir.
-- Escrita SO pela RPC criar_requisicao_com_trajeto (parte 2): o gatilho de INSERT exige o marcador
-- transacional `sisveiculos.registro_trajeto` = '<requisicao_id>' (AG003 sem ele) e a flag ligada (AG047).
-- Auditoria: uma linha por insercao (tabela 'requisicoes', acao 'trajeto_mapa_registrado', ator = dono da
-- requisicao), SEM rotulos, coordenadas nem geometria. ck_auditoria_acao: 33 vigentes -> 35 (as duas acoes
-- novas entram juntas para recriar o CHECK uma vez so). ck_auditoria_tabela nao muda.
-- Rotulos: 1 a 200 caracteres, sem caractere de controle e sem coordenadas (dois decimais com 3+ casas, decimal
-- com grau, graus/minutos) nem URL.
-- D4 (origem sem numero) e garantida pelo backend: no banco, proibir digitos recusaria enderecos como "104 Norte".
-- Origem APROXIMADA (decisao do dono, 2026-11-29): no maximo 3 casas decimais (cerca de 110 m), porque pode ser a
-- residencia do servidor. O backend arredonda ANTES de calcular a rota, para a geometria nao revelar o ponto
-- exato; o CHECK recusa (nao arredonda) o que vier mais preciso. O destino segue com 6 casas.
-- RLS deny-by-default; service_role so SELECT. LGPD: nao logar. Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Tabela (a PK ja indexa a FK)
-- ---------------------------------------------------------------------------
create table if not exists public.requisicoes_trajetos (
  requisicao_id     uuid primary key references public.requisicoes (id) on delete restrict,
  origem_rotulo     text not null,
  origem_latitude   numeric(9, 6) not null,
  origem_longitude  numeric(9, 6) not null,
  destino_rotulo    text not null,
  destino_latitude  numeric(9, 6) not null,
  destino_longitude numeric(9, 6) not null,
  distancia_m       integer not null,
  duracao_s         integer not null,
  geometria         text not null,
  provedor          text not null,
  registrado_em     timestamptz not null default now(),

  -- Os CHECKs dos rotulos vem logo abaixo (mesma regra para os dois).
  -- NaN e recusado pelos intervalos (NaN > qualquer numero no Postgres).
  constraint ck_requisicoes_trajetos_origem_latitude check (origem_latitude between -90 and 90),
  constraint ck_requisicoes_trajetos_origem_longitude check (origem_longitude between -180 and 180),
  constraint ck_requisicoes_trajetos_destino_latitude check (destino_latitude between -90 and 90),
  constraint ck_requisicoes_trajetos_destino_longitude check (destino_longitude between -180 and 180),
  constraint ck_requisicoes_trajetos_origem_aproximada check (
    origem_latitude = round(origem_latitude, 3) and origem_longitude = round(origem_longitude, 3)),
  constraint ck_requisicoes_trajetos_distancia check (distancia_m between 0 and 500000),  -- D10: 500 km
  constraint ck_requisicoes_trajetos_duracao check (duracao_s between 0 and 604800),
  constraint ck_requisicoes_trajetos_geometria check (char_length(geometria) between 1 and 100000),
  constraint ck_requisicoes_trajetos_provedor check (provedor ~ '^[a-z][a-z0-9_]{0,39}$')
);

-- Rotulos: espelha tem_coordenadas() de backend/app/mapa/provedores.py (mudou um, mude o outro). Nenhum padrao
-- depende do sinal, entao o menos Unicode nao contorna a recusa.
do $$
declare
  v text;
begin
  foreach v in array array['origem_rotulo', 'destino_rotulo'] loop
    execute format('alter table public.requisicoes_trajetos drop constraint if exists %I',
                   'ck_requisicoes_trajetos_' || v);
    execute format($f$
      alter table public.requisicoes_trajetos add constraint %1$I check (
        char_length(%2$I) <= 200 and char_length(btrim(%2$I)) >= 1
        and %2$I !~ '[[:cntrl:]]'
        -- dois decimais com 3 ou mais casas, com qualquer coisa entre eles
        and %2$I !~ '[0-9][.,][0-9]{3,}.*[0-9][.,][0-9]{3,}'
        -- decimal seguido de grau
        and %2$I !~* '[0-9][.,][0-9]+[[:space:]]*([°º˚]|graus?)'
        -- graus e minutos
        and %2$I !~ '[0-9]{1,3}[[:space:]]*[°º˚][[:space:]]*[0-9]{1,2}[[:space:]]*[''’′]'
        -- URL
        and %2$I !~* '://|www[.]|geo:[-+]?[0-9]|[a-z0-9][.](com|br|org|net|app|co|gl|link)[/?]')
    $f$, 'ck_requisicoes_trajetos_' || v, v);
  end loop;
end
$$;

comment on table public.requisicoes_trajetos is
  'Trajeto no mapa da requisicao (recurso opcional). Dado sensivel: so o backend le. Append-only; escrita so pela RPC criar_requisicao_com_trajeto; retencao de 12 meses.';

-- Usado pelo expurgo mensal.
create index if not exists ix_requisicoes_trajetos_registrado_em
  on public.requisicoes_trajetos (registrado_em);

-- ---------------------------------------------------------------------------
-- 2. RLS deny-by-default e grants minimos
-- ---------------------------------------------------------------------------
alter table public.requisicoes_trajetos enable row level security;

drop policy if exists requisicoes_trajetos_sem_acesso_api on public.requisicoes_trajetos;
create policy requisicoes_trajetos_sem_acesso_api on public.requisicoes_trajetos
  for all to anon, authenticated using (false) with check (false);

revoke all on table public.requisicoes_trajetos from public, anon, authenticated, service_role;
grant select on table public.requisicoes_trajetos to service_role;

-- ---------------------------------------------------------------------------
-- 3. Append-only (nao recria: a parte 3 troca a funcao do gatilho de imutabilidade)
-- ---------------------------------------------------------------------------
do $$
begin
  if not exists (select 1 from pg_trigger where tgrelid = 'public.requisicoes_trajetos'::regclass
                    and tgname = 'trg_requisicoes_trajetos_imutavel') then
    create trigger trg_requisicoes_trajetos_imutavel
      before update or delete on public.requisicoes_trajetos
      for each row execute function public.bloquear_alteracao();
  end if;
end
$$;
alter table public.requisicoes_trajetos enable always trigger trg_requisicoes_trajetos_imutavel;

drop trigger if exists trg_requisicoes_trajetos_sem_truncate on public.requisicoes_trajetos;
create trigger trg_requisicoes_trajetos_sem_truncate
  before truncate on public.requisicoes_trajetos
  for each statement execute function public.bloquear_alteracao();
alter table public.requisicoes_trajetos enable always trigger trg_requisicoes_trajetos_sem_truncate;

-- ---------------------------------------------------------------------------
-- 4. Auditoria: duas acoes novas (preserva as 33 vigentes; recusa lista inesperada, inclusive pela quantidade:
--    33 na primeira vez ou 35, com as duas novas, na reexecucao; um valor a mais seria perdido ao recriar)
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
    'criada', 'transicao', 'convite_criado', 'convite_usado', 'convite_revogado',
    'perfil_criado', 'perfil_alterado', 'perfil_unidade_alterada', 'admin_semeado',
    'configuracao_alterada', 'veiculo_criado', 'veiculo_alterado', 'acao_administrativa', 'acesso_negado',
    'checklist_registrado', 'foto_perfil_alterada', 'foto_perfil_removida', 'relatorio_gerado',
    'relatorio_enviado', 'motorista_designado', 'localizacao_registrada', 'localizacao_lida',
    'localizacao_expurgada', 'saudacao_excluida', 'passkey_cadastrada', 'passkey_revogada',
    'passkey_autenticada', 'passkey_falha', 'passkey_regressao_contador', 'passkey_desafio_invalido',
    'dados_exportados', 'dados_importados', 'perfil_telefone_alterado'
  ] loop
    if v_def is null or position('''' || v || '''' in v_def) = 0 then
      raise exception 'ck_auditoria_acao vigente sem o valor % (lista inesperada; revisar antes de recriar).', v;
    end if;
  end loop;

  select count(*) into v_n from regexp_matches(v_def, '''[^'']*''', 'g');
  v_esperado := case when position('''trajeto_mapa_registrado''' in v_def) > 0
                      and position('''trajeto_mapa_expurgado''' in v_def) > 0 then 35 else 33 end;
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
    'trajeto_mapa_registrado', 'trajeto_mapa_expurgado'
  ));

-- ---------------------------------------------------------------------------
-- 5. Validacao (BEFORE INSERT). Flag lida sem FOR SHARE (convencao das migrations 18/22).
-- ---------------------------------------------------------------------------
create or replace function public.requisicoes_trajetos_validar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ligado boolean;
begin
  new.registrado_em := clock_timestamp();  -- carimbo do servidor

  if new.requisicao_id is null
     or coalesce(current_setting('sisveiculos.registro_trajeto', true), '')
        is distinct from new.requisicao_id::text then
    raise exception 'O trajeto no mapa só é gravado na criação da requisição.' using errcode = 'AG003';
  end if;

  select trajeto_mapa into v_ligado from public.configuracoes where id;
  if not coalesce(v_ligado, false) then
    raise exception 'O trajeto no mapa está desligado em Configurações.' using errcode = 'AG047';
  end if;

  return new;
end;
$$;

revoke all on function public.requisicoes_trajetos_validar() from public, anon, authenticated, service_role;

drop trigger if exists trg_requisicoes_trajetos_validar on public.requisicoes_trajetos;
create trigger trg_requisicoes_trajetos_validar
  before insert on public.requisicoes_trajetos
  for each row execute function public.requisicoes_trajetos_validar();
alter table public.requisicoes_trajetos enable always trigger trg_requisicoes_trajetos_validar;

-- ---------------------------------------------------------------------------
-- 6. Auditoria da insercao (AFTER INSERT), sem rotulos, coordenadas nem geometria
-- ---------------------------------------------------------------------------
create or replace function public.requisicoes_trajetos_auditar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
  select 'requisicoes', r.id, 'trajeto_mapa_registrado', r.usuario_id, null, null,
         jsonb_build_object('recurso', 'trajeto_mapa')
    from public.requisicoes r
   where r.id = new.requisicao_id;
  return null;
end;
$$;

revoke all on function public.requisicoes_trajetos_auditar() from public, anon, authenticated, service_role;

drop trigger if exists trg_requisicoes_trajetos_auditoria on public.requisicoes_trajetos;
create trigger trg_requisicoes_trajetos_auditoria
  after insert on public.requisicoes_trajetos
  for each row execute function public.requisicoes_trajetos_auditar();
alter table public.requisicoes_trajetos enable always trigger trg_requisicoes_trajetos_auditoria;

-- ---------------------------------------------------------------------------
-- Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v     text;
  d     text;
  v_oid oid;
begin
  if not (select relrowsecurity from pg_class where oid = 'public.requisicoes_trajetos'::regclass) then
    raise exception 'RLS desligado em requisicoes_trajetos.';
  end if;
  if has_table_privilege('anon', 'public.requisicoes_trajetos', 'select, insert, update, delete, truncate')
     or has_table_privilege('authenticated', 'public.requisicoes_trajetos', 'select, insert, update, delete, truncate') then
    raise exception 'anon/authenticated com privilegio em requisicoes_trajetos.';
  end if;
  if not has_table_privilege('service_role', 'public.requisicoes_trajetos', 'select')
     or has_table_privilege('service_role', 'public.requisicoes_trajetos', 'insert, update, delete, truncate') then
    raise exception 'service_role deve ter somente SELECT em requisicoes_trajetos.';
  end if;

  foreach v in array array['origem_rotulo', 'destino_rotulo', 'origem_latitude', 'origem_longitude',
                           'destino_latitude', 'destino_longitude', 'origem_aproximada', 'distancia', 'duracao',
                           'geometria', 'provedor'] loop
    if not exists (select 1 from pg_constraint where conrelid = 'public.requisicoes_trajetos'::regclass
                      and conname = 'ck_requisicoes_trajetos_' || v and convalidated) then
      raise exception 'Constraint ck_requisicoes_trajetos_% ausente.', v;
    end if;
  end loop;
  foreach v in array array['origem_rotulo', 'destino_rotulo'] loop
    select pg_get_constraintdef(oid) into d from pg_constraint
     where conrelid = 'public.requisicoes_trajetos'::regclass and conname = 'ck_requisicoes_trajetos_' || v;
    if position('://' in d) = 0 or position('graus?' in d) = 0 or position('{3,}.*' in d) = 0 then
      raise exception 'ck_requisicoes_trajetos_% nao recusa coordenadas e URL.', v;
    end if;
  end loop;
  select pg_get_constraintdef(oid) into d from pg_constraint
   where conrelid = 'public.requisicoes_trajetos'::regclass and conname = 'ck_requisicoes_trajetos_origem_aproximada';
  if position('round(origem_latitude, 3)' in d) = 0 or position('round(origem_longitude, 3)' in d) = 0 then
    raise exception 'ck_requisicoes_trajetos_origem_aproximada nao limita a origem a 3 casas.';
  end if;
  if not exists (select 1 from pg_constraint where conrelid = 'public.requisicoes_trajetos'::regclass
                    and contype = 'f' and confrelid = 'public.requisicoes'::regclass and confdeltype = 'r') then
    raise exception 'FK RESTRICT de requisicoes_trajetos para requisicoes ausente.';
  end if;

  foreach v in array array['imutavel', 'sem_truncate', 'validar', 'auditoria'] loop
    if not exists (select 1 from pg_trigger where tgrelid = 'public.requisicoes_trajetos'::regclass
                      and tgname = 'trg_requisicoes_trajetos_' || v and tgenabled = 'A' and not tgisinternal) then
      raise exception 'Gatilho trg_requisicoes_trajetos_% ausente ou nao esta em ENABLE ALWAYS.', v;
    end if;
  end loop;

  foreach v in array array['public.requisicoes_trajetos_validar()', 'public.requisicoes_trajetos_auditar()'] loop
    v_oid := to_regprocedure(v);
    if v_oid is null
       or not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
       or has_function_privilege('anon', v_oid, 'execute')
       or has_function_privilege('authenticated', v_oid, 'execute')
       or has_function_privilege('service_role', v_oid, 'execute') then
      raise exception 'Funcao % ausente, sem SECURITY DEFINER/search_path ou executavel pela API.', v;
    end if;
  end loop;

  select pg_get_constraintdef(oid) into d from pg_constraint
   where conrelid = 'public.auditoria'::regclass and conname = 'ck_auditoria_acao';
  foreach v in array array['trajeto_mapa_registrado', 'trajeto_mapa_expurgado', 'perfil_telefone_alterado'] loop
    if d is null or position('''' || v || '''' in d) = 0 then
      raise exception 'ck_auditoria_acao sem o valor %.', v;
    end if;
  end loop;
end
$$;

notify pgrst, 'reload schema';
