-- Migration: schema bi (views para Looker Studio) e role looker_reader (somente leitura).
-- JA APLICADA no banco com esta versao (20261121235930); este arquivo apenas versiona no repositorio.
-- Idempotente (create if not exists / create or replace). Nao altera nenhuma tabela de public.

create schema if not exists bi;
revoke all on schema bi from public, anon, authenticated;
alter default privileges in schema bi revoke all on tables from public, anon, authenticated;

create or replace view bi.vw_viagens with (security_invoker = false) as
select
  r.id as requisicao_id,
  r.veiculo_id,
  v.descricao as veiculo,
  v.placa,
  r.unidade::text as unidade,
  (r.saida_real_em at time zone 'America/Sao_Paulo') as saida_local,
  (r.chegada_real_em at time zone 'America/Sao_Paulo') as chegada_local,
  (r.saida_real_em at time zone 'America/Sao_Paulo')::date as data_saida,
  r.km_saida,
  r.km_chegada,
  r.km_percorrido,
  case
    when r.km_percorrido is null then 'sem_km'
    when r.km_percorrido < 0 or r.km_percorrido > 500 then 'suspeito'
    else 'valido'
  end as qualidade_km,
  case
    when r.km_percorrido is not null and r.km_percorrido >= 0 and r.km_percorrido <= 500
    then r.km_percorrido
  end as km_valido,
  case
    when r.chegada_real_em is null then null
    else round(extract(epoch from (r.chegada_real_em - r.saida_real_em)) / 3600.0, 2)
  end::numeric(10,2) as duracao_horas,
  coalesce(
    (r.chegada_real_em at time zone 'America/Sao_Paulo')::date
      <> (r.saida_real_em at time zone 'America/Sao_Paulo')::date,
    false
  ) as cruzou_dia,
  (r.motorista_id is not null) as tem_motorista,
  case when r.motorista_id is not null then left(md5(r.motorista_id::text), 8) end as motorista_ref
from public.requisicoes r
join public.veiculos v on v.id = r.veiculo_id
where r.status = 'concluida' and r.saida_real_em is not null;

create or replace view bi.vw_requisicoes with (security_invoker = false) as
select
  r.id as requisicao_id,
  v.descricao as veiculo,
  r.unidade::text as unidade,
  r.status::text as status,
  (r.criado_em at time zone 'America/Sao_Paulo') as criada_local,
  (r.criado_em at time zone 'America/Sao_Paulo')::date as data_criacao,
  (r.hora_saida at time zone 'America/Sao_Paulo') as hora_saida_prevista_local,
  (r.autorizado_em at time zone 'America/Sao_Paulo') as autorizada_local,
  case when r.autorizado_em is not null
    then round(extract(epoch from (r.autorizado_em - r.criado_em)) / 60.0)::int end as minutos_ate_autorizacao,
  (r.saida_real_em at time zone 'America/Sao_Paulo') as saida_real_local,
  case when r.saida_real_em is not null
    then round(extract(epoch from (r.saida_real_em - r.hora_saida)) / 60.0)::int end as atraso_saida_min,
  (r.chegada_real_em at time zone 'America/Sao_Paulo') as chegada_real_local,
  (r.motorista_id is not null) as tem_motorista
from public.requisicoes r
left join public.veiculos v on v.id = r.veiculo_id;

comment on view bi.vw_viagens is 'BI/Looker Studio. Uma linha por viagem concluida. Owner postgres, security_invoker=false DE PROPOSITO: a role looker_reader nao passa pelo RLS de public. Sem dados pessoais (sem nome, trajeto, observacao, contatos, coordenadas, ids de usuario). Horarios em America/Sao_Paulo sem fuso; KM conta no dia da saida.';
comment on view bi.vw_requisicoes is 'BI/Looker Studio. Uma linha por requisicao. Owner postgres, security_invoker=false DE PROPOSITO: a role looker_reader nao passa pelo RLS de public. Sem dados pessoais nem texto livre. Horarios em America/Sao_Paulo sem fuso.';

revoke all on bi.vw_viagens, bi.vw_requisicoes from public, anon, authenticated;

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'looker_reader') then
    create role looker_reader login noinherit nobypassrls nosuperuser nocreatedb nocreaterole connection limit 5;
  else
    alter role looker_reader login noinherit nobypassrls nosuperuser nocreatedb nocreaterole connection limit 5;
  end if;
end $$;
alter role looker_reader set statement_timeout = '15s';

revoke all on all tables in schema public from looker_reader;
revoke all on all sequences in schema public from looker_reader;
revoke all on all functions in schema public from looker_reader;
revoke all on schema public from looker_reader;

grant usage on schema bi to looker_reader;
grant select on bi.vw_viagens, bi.vw_requisicoes to looker_reader;
