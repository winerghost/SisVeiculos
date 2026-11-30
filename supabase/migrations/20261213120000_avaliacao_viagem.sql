-- Migration: recurso opcional "Avaliacao da viagem" (flag configuracoes.avaliacao_viagem).
-- Nova migration; nao edita as anteriores. Idempotente. Depende de 20261212120000 (configuracoes_validar,
-- 23 chaves) e de 20261211120000 (35 acoes em ck_auditoria_acao).
--
-- Regras (decisoes do dono, 2026-11-29): so o solicitante da requisicao concluida avalia, uma unica vez, nota
-- de 1 a 5 e comentario opcional de ate 300 caracteres, ate 7 dias apos a chegada registrada. A nota NUNCA vai
-- ao n8n. Append-only; escrita so pela RPC avaliar_viagem; o gatilho de INSERT reconfere tudo pelo relogio do
-- banco. Auditoria sem nota nem comentario.
-- Erros: AG062 recurso desligado; AG063 requisicao inexistente ou de outro usuario; AG064 nao concluida;
-- AG065 prazo encerrado; 23505 ja avaliada.
-- Exportacao/importacao de dados: flag e tabela FORA. Retencao do comentario: ainda nao definida.
-- Deploy: aplicar (db push) ANTES do --build. RLS deny-by-default; service_role so SELECT. Fuso: timestamptz.

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Flag
-- ---------------------------------------------------------------------------
alter table public.configuracoes
  add column if not exists avaliacao_viagem boolean not null default false;

comment on column public.configuracoes.avaliacao_viagem is
  'Recurso opcional: o solicitante avalia a viagem concluida (nota e comentario). Desligado por padrao.';

-- ---------------------------------------------------------------------------
-- 2. configuracoes_validar (24 chaves)
-- ---------------------------------------------------------------------------
create or replace function public.configuracoes_validar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ator  uuid := new.alterado_por;
  v_chave text;
begin
  new.alterado_por := null;  -- nunca persiste

  if new.quilometragem is not distinct from old.quilometragem
     and new.abastecimento_manutencao is not distinct from old.abastecimento_manutencao
     and new.checklist is not distinct from old.checklist
     and new.mfa is not distinct from old.mfa
     and new.relatorio_email is not distinct from old.relatorio_email
     and new.relatorio_whatsapp is not distinct from old.relatorio_whatsapp
     and new.notificacao_email_criticos is not distinct from old.notificacao_email_criticos
     and new.motorista is not distinct from old.motorista
     and new.motorista_registra is not distinct from old.motorista_registra
     and new.motorista_localizacao is not distinct from old.motorista_localizacao
     and new.vigilante_km is not distinct from old.vigilante_km
     and new.autorizador_decide_propria is not distinct from old.autorizador_decide_propria
     and new.autorizador_km is not distinct from old.autorizador_km
     and new.notificacao_push is not distinct from old.notificacao_push
     and new.indicador_conectividade is not distinct from old.indicador_conectividade
     and new.feedback_tatil is not distinct from old.feedback_tatil
     and new.leitor_qr_veiculos is not distinct from old.leitor_qr_veiculos
     and new.voz_campos is not distinct from old.voz_campos
     and new.passkeys is not distinct from old.passkeys
     and new.motorista_km is not distinct from old.motorista_km
     and new.compartilhar_imagem is not distinct from old.compartilhar_imagem
     and new.trajeto_mapa is not distinct from old.trajeto_mapa
     and new.chegada_prevista is not distinct from old.chegada_prevista
     and new.avaliacao_viagem is not distinct from old.avaliacao_viagem then
    return new;
  end if;

  perform privado.exigir_admin_ativo(v_ator);

  if new.abastecimento_manutencao and not new.quilometragem then
    raise exception 'Abastecimento e manutenção exigem a Quilometragem ligada.'
      using errcode = 'AG010';
  end if;

  if new.motorista_registra and not new.motorista then
    raise exception 'O registro de saída e chegada pelo motorista exige o Perfil Motorista ligado.'
      using errcode = 'AG010';
  end if;

  if new.motorista_localizacao and not new.motorista_registra then
    raise exception 'A localização do motorista exige o registro de saída e chegada pelo motorista ligado.'
      using errcode = 'AG010';
  end if;

  if new.vigilante_km and not new.quilometragem then
    if old.quilometragem and old.vigilante_km then
      -- Caminho inverso (achado B4): desligar a Quilometragem com o KM do vigilante ligado.
      raise exception 'Desligue o KM do vigilante antes de desligar a Quilometragem.'
        using errcode = 'AG010';
    end if;
    raise exception 'O KM do vigilante exige a Quilometragem ligada.'
      using errcode = 'AG010';
  end if;

  if new.autorizador_km and not new.quilometragem then
    if old.quilometragem and old.autorizador_km then
      -- Caminho inverso: desligar a Quilometragem com o KM do autorizador ligado.
      raise exception 'Desligue o KM do autorizador antes de desligar a Quilometragem.'
        using errcode = 'AG010';
    end if;
    raise exception 'O KM do autorizador exige a Quilometragem ligada.'
      using errcode = 'AG010';
  end if;

  -- KM pelo motorista exige Quilometragem E registro de saida e chegada pelo motorista.
  if new.motorista_km and not new.quilometragem then
    if old.quilometragem and old.motorista_km then
      -- Caminho inverso: desligar a Quilometragem com o KM do motorista ligado.
      raise exception 'Desligue o KM do motorista antes de desligar a Quilometragem.'
        using errcode = 'AG010';
    end if;
    raise exception 'O KM do motorista exige a Quilometragem ligada.'
      using errcode = 'AG010';
  end if;

  if new.motorista_km and not new.motorista_registra then
    if old.motorista_registra and old.motorista_km then
      -- Caminho inverso: desligar o registro pelo motorista com o KM do motorista ligado.
      raise exception 'Desligue o KM do motorista antes de desligar o registro de saída e chegada pelo motorista.'
        using errcode = 'AG010';
    end if;
    raise exception 'O KM do motorista exige o registro de saída e chegada pelo motorista ligado.'
      using errcode = 'AG010';
  end if;

  -- Chegada prevista usa a duracao da rota: exige o Trajeto no mapa.
  if new.chegada_prevista and not new.trajeto_mapa then
    if old.trajeto_mapa and old.chegada_prevista then
      raise exception 'Desligue a Chegada prevista antes de desligar o Trajeto no mapa.'
        using errcode = 'AG010';
    end if;
    raise exception 'A Chegada prevista exige o Trajeto no mapa ligado.'
      using errcode = 'AG010';
  end if;

  for v_chave in
    select chave
      from jsonb_object_keys(to_jsonb(new)) as chave
     where chave = any (array['quilometragem', 'abastecimento_manutencao', 'checklist', 'mfa',
                              'relatorio_email', 'relatorio_whatsapp', 'notificacao_email_criticos',
                              'motorista', 'motorista_registra', 'motorista_localizacao',
                              'vigilante_km', 'autorizador_decide_propria', 'autorizador_km',
                              'notificacao_push',
                              'indicador_conectividade', 'feedback_tatil', 'leitor_qr_veiculos',
                              'voz_campos', 'passkeys',
                              'motorista_km',
                              'compartilhar_imagem',
                              'trajeto_mapa',
                              'chegada_prevista',
                              'avaliacao_viagem'])
       and (to_jsonb(new) -> chave) is distinct from (to_jsonb(old) -> chave)
  loop
    insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
    values ('configuracoes', null, 'configuracao_alterada', v_ator,
            to_jsonb(old) ->> v_chave, to_jsonb(new) ->> v_chave,
            jsonb_build_object('recurso', v_chave));
  end loop;

  return new;
end;
$$;

revoke all on function public.configuracoes_validar() from public, anon, authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 3. Tabela (a PK ja indexa a FK e garante uma avaliacao por requisicao)
-- ---------------------------------------------------------------------------
create table if not exists public.avaliacoes_viagem (
  requisicao_id uuid primary key references public.requisicoes (id) on delete restrict,
  usuario_id    uuid not null references public.perfis (id) on delete restrict,
  nota          smallint not null,
  comentario    text,
  registrada_em timestamptz not null default now(),

  constraint ck_avaliacoes_viagem_nota check (nota between 1 and 5),
  -- quebra de linha e a unica excecao entre os caracteres de controle
  constraint ck_avaliacoes_viagem_comentario check (
    comentario is null or (char_length(comentario) <= 300 and char_length(btrim(comentario)) >= 1
      and replace(comentario, chr(10), '') !~ '[[:cntrl:]]'))
);

comment on table public.avaliacoes_viagem is
  'Avaliacao da viagem pelo solicitante (recurso opcional). Comentario e texto livre: nunca em log, n8n, IA, relatorios, calendario ou push. Append-only; escrita so pela RPC avaliar_viagem.';

create index if not exists ix_avaliacoes_viagem_usuario on public.avaliacoes_viagem (usuario_id);

alter table public.avaliacoes_viagem enable row level security;

drop policy if exists avaliacoes_viagem_sem_acesso_api on public.avaliacoes_viagem;
create policy avaliacoes_viagem_sem_acesso_api on public.avaliacoes_viagem
  for all to anon, authenticated using (false) with check (false);

revoke all on table public.avaliacoes_viagem from public, anon, authenticated, service_role;
grant select on table public.avaliacoes_viagem to service_role;

drop trigger if exists trg_avaliacoes_viagem_imutavel on public.avaliacoes_viagem;
create trigger trg_avaliacoes_viagem_imutavel
  before update or delete on public.avaliacoes_viagem
  for each row execute function public.bloquear_alteracao();
alter table public.avaliacoes_viagem enable always trigger trg_avaliacoes_viagem_imutavel;

drop trigger if exists trg_avaliacoes_viagem_sem_truncate on public.avaliacoes_viagem;
create trigger trg_avaliacoes_viagem_sem_truncate
  before truncate on public.avaliacoes_viagem
  for each statement execute function public.bloquear_alteracao();
alter table public.avaliacoes_viagem enable always trigger trg_avaliacoes_viagem_sem_truncate;

-- ---------------------------------------------------------------------------
-- 4. Auditoria: uma acao nova (preserva as 35 vigentes; recusa lista inesperada, inclusive pela quantidade)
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
    'criada', 'transicao', 'convite_criado', 'convite_usado',
    'convite_revogado', 'perfil_criado', 'perfil_alterado', 'perfil_unidade_alterada',
    'admin_semeado', 'configuracao_alterada', 'veiculo_criado', 'veiculo_alterado',
    'acao_administrativa', 'acesso_negado', 'checklist_registrado', 'foto_perfil_alterada',
    'foto_perfil_removida', 'relatorio_gerado', 'relatorio_enviado', 'motorista_designado',
    'localizacao_registrada', 'localizacao_lida', 'localizacao_expurgada', 'saudacao_excluida',
    'passkey_cadastrada', 'passkey_revogada', 'passkey_autenticada', 'passkey_falha',
    'passkey_regressao_contador', 'passkey_desafio_invalido', 'dados_exportados', 'dados_importados',
    'perfil_telefone_alterado', 'trajeto_mapa_registrado', 'trajeto_mapa_expurgado'
  ] loop
    if v_def is null or position('''' || v || '''' in v_def) = 0 then
      raise exception 'ck_auditoria_acao vigente sem o valor % (lista inesperada; revisar antes de recriar).', v;
    end if;
  end loop;

  select count(*) into v_n from regexp_matches(v_def, '''[^'']*''', 'g');
  v_esperado := case when position('''viagem_avaliada''' in v_def) > 0 then 36 else 35 end;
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
    'viagem_avaliada'
  ));

-- ---------------------------------------------------------------------------
-- 5. Validacao (BEFORE INSERT) e auditoria (AFTER INSERT)
-- ---------------------------------------------------------------------------
create or replace function public.avaliacoes_viagem_validar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_ligado  boolean;
  v_dono    uuid;
  v_status  text;
  v_chegada timestamptz;
begin
  new.registrada_em := clock_timestamp();  -- carimbo do servidor

  select avaliacao_viagem into v_ligado from public.configuracoes where id;
  if not coalesce(v_ligado, false) then
    raise exception 'A avaliação da viagem está desligada em Configurações.' using errcode = 'AG062';
  end if;

  select r.usuario_id, r.status::text, r.chegada_real_em into v_dono, v_status, v_chegada
    from public.requisicoes r where r.id = new.requisicao_id;
  if v_dono is null or v_dono is distinct from new.usuario_id
     or not exists (select 1 from public.perfis p where p.id = new.usuario_id and p.ativo) then
    raise exception 'Requisição não encontrada.' using errcode = 'AG063';
  end if;
  if v_status <> 'concluida' or v_chegada is null then
    raise exception 'Só é possível avaliar uma viagem concluída.' using errcode = 'AG064';
  end if;
  if new.registrada_em > v_chegada + interval '7 days' then
    raise exception 'O prazo para avaliar esta viagem terminou.' using errcode = 'AG065';
  end if;

  return new;
end;
$$;

revoke all on function public.avaliacoes_viagem_validar() from public, anon, authenticated, service_role;

drop trigger if exists trg_avaliacoes_viagem_validar on public.avaliacoes_viagem;
create trigger trg_avaliacoes_viagem_validar
  before insert on public.avaliacoes_viagem
  for each row execute function public.avaliacoes_viagem_validar();
alter table public.avaliacoes_viagem enable always trigger trg_avaliacoes_viagem_validar;

create or replace function public.avaliacoes_viagem_auditar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  insert into public.auditoria (tabela, registro_id, acao, ator_id, de, para, detalhes)
  values ('requisicoes', new.requisicao_id, 'viagem_avaliada', new.usuario_id, null, null,
          jsonb_build_object('recurso', 'avaliacao_viagem'));
  return null;
end;
$$;

revoke all on function public.avaliacoes_viagem_auditar() from public, anon, authenticated, service_role;

drop trigger if exists trg_avaliacoes_viagem_auditoria on public.avaliacoes_viagem;
create trigger trg_avaliacoes_viagem_auditoria
  after insert on public.avaliacoes_viagem
  for each row execute function public.avaliacoes_viagem_auditar();
alter table public.avaliacoes_viagem enable always trigger trg_avaliacoes_viagem_auditoria;

-- ---------------------------------------------------------------------------
-- 6. RPC (unico caminho de escrita da API)
-- ---------------------------------------------------------------------------
create or replace function public.avaliar_viagem(
  p_requisicao_id uuid,
  p_usuario_id uuid,
  p_nota smallint,
  p_comentario text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_linha public.avaliacoes_viagem;
begin
  insert into public.avaliacoes_viagem (requisicao_id, usuario_id, nota, comentario)
  values (p_requisicao_id, p_usuario_id, p_nota, p_comentario)
  returning * into v_linha;
  return to_jsonb(v_linha);
end;
$$;

comment on function public.avaliar_viagem(uuid, uuid, smallint, text) is
  'Grava a avaliacao da viagem; as regras ficam no gatilho de insercao. Somente service_role.';

revoke all on function public.avaliar_viagem(uuid, uuid, smallint, text) from public, anon, authenticated;
grant execute on function public.avaliar_viagem(uuid, uuid, smallint, text) to service_role;

-- ---------------------------------------------------------------------------
-- 7. Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v     text;
  v_def text;
  v_oid oid;
begin
  if not exists (select 1 from information_schema.columns
                  where table_schema = 'public' and table_name = 'configuracoes'
                    and column_name = 'avaliacao_viagem' and data_type = 'boolean'
                    and is_nullable = 'NO' and column_default = 'false') then
    raise exception 'configuracoes.avaliacao_viagem deve ser boolean not null default false.';
  end if;

  v_def := pg_get_functiondef(to_regprocedure('public.configuracoes_validar()'));
  foreach v in array array['quilometragem', 'abastecimento_manutencao', 'checklist', 'mfa', 'relatorio_email', 'relatorio_whatsapp', 'notificacao_email_criticos', 'motorista', 'motorista_registra', 'motorista_localizacao', 'vigilante_km', 'autorizador_decide_propria', 'autorizador_km', 'notificacao_push', 'indicador_conectividade', 'feedback_tatil', 'leitor_qr_veiculos', 'voz_campos', 'passkeys', 'motorista_km', 'compartilhar_imagem', 'trajeto_mapa', 'chegada_prevista', 'avaliacao_viagem']
  loop
    if position('''' || v || '''' in v_def) = 0 then
      raise exception 'configuracoes_validar nao audita %.', v;
    end if;
    if position('new.' || v || ' is not distinct from old.' || v in v_def) = 0 then
      raise exception 'configuracoes_validar sem % no early-return.', v;
    end if;
  end loop;
  if position('privado.exigir_admin_ativo' in v_def) = 0
     or position('A Chegada prevista exige o Trajeto no mapa ligado.' in v_def) = 0 then
    raise exception 'configuracoes_validar perdeu regra anterior.';
  end if;

  if not (select relrowsecurity from pg_class where oid = 'public.avaliacoes_viagem'::regclass) then
    raise exception 'RLS desligado em avaliacoes_viagem.';
  end if;
  if has_table_privilege('anon', 'public.avaliacoes_viagem', 'select, insert, update, delete, truncate')
     or has_table_privilege('authenticated', 'public.avaliacoes_viagem', 'select, insert, update, delete, truncate') then
    raise exception 'anon/authenticated com privilegio em avaliacoes_viagem.';
  end if;
  if not has_table_privilege('service_role', 'public.avaliacoes_viagem', 'select')
     or has_table_privilege('service_role', 'public.avaliacoes_viagem', 'insert, update, delete, truncate') then
    raise exception 'service_role deve ter somente SELECT em avaliacoes_viagem.';
  end if;
  foreach v in array array['imutavel', 'sem_truncate', 'validar', 'auditoria'] loop
    if not exists (select 1 from pg_trigger where tgrelid = 'public.avaliacoes_viagem'::regclass
                      and tgname = 'trg_avaliacoes_viagem_' || v and tgenabled = 'A' and not tgisinternal) then
      raise exception 'Gatilho trg_avaliacoes_viagem_% ausente ou nao esta em ENABLE ALWAYS.', v;
    end if;
  end loop;
  foreach v in array array['public.configuracoes_validar()', 'public.avaliacoes_viagem_validar()',
                           'public.avaliacoes_viagem_auditar()', 'public.avaliar_viagem(uuid, uuid, smallint, text)'] loop
    v_oid := to_regprocedure(v);
    if v_oid is null
       or not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
       or has_function_privilege('anon', v_oid, 'execute')
       or has_function_privilege('authenticated', v_oid, 'execute') then
      raise exception 'Funcao % ausente, sem SECURITY DEFINER/search_path ou executavel pela API publica.', v;
    end if;
  end loop;
  if not has_function_privilege('service_role', 'public.avaliar_viagem(uuid, uuid, smallint, text)', 'execute') then
    raise exception 'service_role sem EXECUTE em avaliar_viagem.';
  end if;
  if 'avaliacao_viagem' = any (privado.dados_colunas('configuracoes')) then
    raise exception 'privado.dados_colunas(configuracoes) exporta avaliacao_viagem (regressao).';
  end if;
end
$$;

notify pgrst, 'reload schema';
