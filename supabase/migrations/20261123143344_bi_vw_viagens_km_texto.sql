-- 0005: adiciona km_saida_txt, km_chegada_txt, km_percorrido_txt ao FINAL de bi.vw_viagens.
-- Texto com travessao quando o KM e nulo (para exibir no Looker em vez de "null").
-- Definicao anterior mantida identica (limite 500 km; status concluida; saida_real_em not null).

BEGIN;

CREATE OR REPLACE VIEW bi.vw_viagens AS
 SELECT r.id AS requisicao_id,
    v.descricao AS veiculo,
    v.placa,
    r.unidade::text AS unidade,
    (r.saida_real_em AT TIME ZONE 'America/Sao_Paulo'::text) AS saida_local,
    (r.chegada_real_em AT TIME ZONE 'America/Sao_Paulo'::text) AS chegada_local,
    (r.saida_real_em AT TIME ZONE 'America/Sao_Paulo'::text)::date AS data_saida,
    r.km_saida,
    r.km_chegada,
    r.km_percorrido,
        CASE
            WHEN r.km_percorrido IS NULL THEN 'sem_km'::text
            WHEN r.km_percorrido < 0 OR r.km_percorrido > 500 THEN 'suspeito'::text
            ELSE 'valido'::text
        END AS qualidade_km,
        CASE
            WHEN r.km_percorrido IS NOT NULL AND r.km_percorrido >= 0 AND r.km_percorrido <= 500 THEN r.km_percorrido
            ELSE NULL::integer
        END AS km_valido,
        CASE
            WHEN r.chegada_real_em IS NULL THEN NULL::numeric
            ELSE round(EXTRACT(epoch FROM r.chegada_real_em - r.saida_real_em) / 3600.0, 2)
        END::numeric(10,2) AS duracao_horas,
    COALESCE((r.chegada_real_em AT TIME ZONE 'America/Sao_Paulo'::text)::date <> (r.saida_real_em AT TIME ZONE 'America/Sao_Paulo'::text)::date, false) AS cruzou_dia,
    r.motorista_id IS NOT NULL AS tem_motorista,
    m.nome AS motorista,
    r.nome_solicitante AS solicitante,
    r.trajeto AS trajeto,
    (r.criado_em AT TIME ZONE 'America/Sao_Paulo') AS criada_local,
    -- novas colunas (somente no fim)
    COALESCE(r.km_saida::text, '—') AS km_saida_txt,
    COALESCE(r.km_chegada::text, '—') AS km_chegada_txt,
    COALESCE(r.km_percorrido::text, '—') AS km_percorrido_txt
   FROM public.requisicoes r
     JOIN public.veiculos v ON v.id = r.veiculo_id
     LEFT JOIN public.perfis m ON m.id = r.motorista_id
  WHERE r.status = 'concluida'::public.status_requisicao AND r.saida_real_em IS NOT NULL;

ALTER VIEW bi.vw_viagens SET (security_invoker = false);
GRANT SELECT ON bi.vw_viagens TO looker_reader;

COMMIT;

-- Verificacao: select count(*), sum(km_valido), count(*) filter (where km_saida_txt='—') from bi.vw_viagens;  -- 46 / 2110 / n
