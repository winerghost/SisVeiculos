-- Migration: bi.vw_viagens passa a mostrar o nome do motorista (decisao do dono do projeto),
-- mantem a placa, remove veiculo_id e motorista_ref; looker_reader fica somente leitura por padrao.
-- JA APLICADA no banco com a versao 20261122001018; este arquivo apenas versiona no repositorio.

drop view if exists bi.vw_viagens;

create view bi.vw_viagens with (security_invoker = false) as
select
  r.id as requisicao_id,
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
  coalesce((r.chegada_real_em at time zone 'America/Sao_Paulo')::date
        <> (r.saida_real_em at time zone 'America/Sao_Paulo')::date, false) as cruzou_dia,
  (r.motorista_id is not null) as tem_motorista,
  m.nome as motorista
from public.requisicoes r
join public.veiculos v on v.id = r.veiculo_id
left join public.perfis m on m.id = r.motorista_id
where r.status = 'concluida' and r.saida_real_em is not null;

comment on view bi.vw_viagens is 'BI: uma linha por viagem concluida. security_invoker=false de proposito (a role looker_reader nao passa pelo RLS). Expoe placa e nome do motorista por decisao do dono do projeto; sem trajeto, observacao, solicitante, contatos, coordenadas ou ids.';

revoke all on bi.vw_viagens from public, anon, authenticated;
grant select on bi.vw_viagens to looker_reader;

alter role looker_reader set default_transaction_read_only = on;
alter role looker_reader set idle_in_transaction_session_timeout = '30s';
