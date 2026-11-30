-- Migration: "Comunicacao na requisicao", parte 3 de 4: notificacoes internas (sino e push). Nova migration; nao
-- edita as anteriores. Idempotente. Depende de 20261214120100 (mensagens) e das notificacoes (20261110120000,
-- 20261113120000, 20261120120000).
--
-- Motivo: avisar os participantes de que ha mensagem, sem o texto (a tabela notificacoes nunca guarda texto).
-- Enviar mensagem nao gera auditoria; por isso o aviso nasce em um gatilho AFTER INSERT na propria tabela.
-- Tipos (nao criticos => nunca e-mail; push generico como os demais; nunca para o autor):
--   mensagem_requisicao -> solicitante (dono) e autorizadores/admins;
--   mensagem_motorista  -> motorista designado atual (que nao seja o dono).
-- No maximo UMA nao lida por usuario e requisicao (indice parcial com lida_em nulo): depois de lida, a proxima
-- mensagem avisa de novo. O indice ux_notificacoes_dedupe nao muda (nao cobre os tipos novos).
-- Falha do aviso nunca desfaz o envio (mesma regra de notificacoes_gerar).
-- Fuso: timestamptz (UTC).

set local lock_timeout = '5s';

-- ---------------------------------------------------------------------------
-- 1. Tipos (preserva os 15 vigentes; recusa lista inesperada, inclusive pela quantidade)
-- ---------------------------------------------------------------------------
do $$
declare
  v_def      text;
  v          text;
  v_n        integer;
  v_esperado integer;
begin
  select pg_get_constraintdef(oid) into v_def from pg_constraint
   where conrelid = 'public.notificacoes'::regclass and conname = 'ck_notificacoes_tipo';
  foreach v in array array[
    'requisicao_nova', 'requisicao_autorizada', 'requisicao_negada', 'requisicao_saida',
    'requisicao_chegada', 'requisicao_cancelada_terceiros', 'requisicao_cancelada_pelo_solicitante',
    'checklist_avaria', 'convite_aceito', 'perfil_alterado_admin', 'configuracao_alterada',
    'sistema_falha_envio', 'motorista_designado', 'motorista_removido', 'viagem_cancelada_motorista'
  ] loop
    if v_def is null or position('''' || v || '''' in v_def) = 0 then
      raise exception 'ck_notificacoes_tipo vigente sem o valor % (lista inesperada; revisar antes de recriar).', v;
    end if;
  end loop;
  select count(*) into v_n from regexp_matches(v_def, '''[^'']*''', 'g');
  v_esperado := case when position('''mensagem_requisicao''' in v_def) > 0 then 17 else 15 end;
  if v_n <> v_esperado then
    raise exception 'ck_notificacoes_tipo vigente com % valores, esperados % (lista inesperada; revisar antes de recriar).',
      v_n, v_esperado;
  end if;
end
$$;

alter table public.notificacoes drop constraint if exists ck_notificacoes_tipo;
alter table public.notificacoes
  add constraint ck_notificacoes_tipo check (tipo in (
    'requisicao_nova', 'requisicao_autorizada', 'requisicao_negada', 'requisicao_saida',
    'requisicao_chegada', 'requisicao_cancelada_terceiros', 'requisicao_cancelada_pelo_solicitante',
    'checklist_avaria', 'convite_aceito', 'perfil_alterado_admin', 'configuracao_alterada',
    'sistema_falha_envio',
    'motorista_designado', 'motorista_removido', 'viagem_cancelada_motorista',
    'mensagem_requisicao', 'mensagem_motorista'));

alter table public.notificacoes drop constraint if exists ck_notificacoes_requisicao_coerente;
alter table public.notificacoes
  add constraint ck_notificacoes_requisicao_coerente check (
    (requisicao_id is not null) = (
      tipo like 'requisicao\_%' or tipo = 'checklist_avaria'
      or tipo in ('motorista_designado', 'motorista_removido', 'viagem_cancelada_motorista',
                  'mensagem_requisicao', 'mensagem_motorista')));

-- Uma nao lida por usuario e requisicao; lida sai do indice e libera o proximo aviso.
create unique index if not exists ux_notificacoes_mensagem_nao_lida
  on public.notificacoes (usuario_id, requisicao_id)
  where tipo in ('mensagem_requisicao', 'mensagem_motorista') and lida_em is null;

-- ---------------------------------------------------------------------------
-- 2. Geracao
-- ---------------------------------------------------------------------------
create or replace function public.mensagens_requisicao_notificar()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_dono      uuid;
  v_motorista uuid;
begin
  begin
    select r.usuario_id, r.motorista_id into v_dono, v_motorista
      from public.requisicoes r where r.id = new.requisicao_id;

    -- privado.notificar ja exclui o autor e os inativos; ON CONFLICT DO NOTHING respeita o indice parcial.
    perform privado.notificar('mensagem_requisicao', new.requisicao_id, null, false, null,
                              new.autor_id, 'staff');
    if privado.mensagens_corte(new.requisicao_id, v_dono) = 0 then  -- dono vigilante fica fora
      perform privado.notificar('mensagem_requisicao', new.requisicao_id, null, false, null,
                                new.autor_id, 'usuario', v_dono);
    end if;
    -- > 0 = acesso pelo caminho do motorista (dono e equipe devolvem 0, ja avisados acima).
    if v_motorista is not null and privado.mensagens_corte(new.requisicao_id, v_motorista) > 0 then
      perform privado.notificar('mensagem_motorista', new.requisicao_id, null, false, null,
                                new.autor_id, 'usuario', v_motorista);
    end if;
  exception when others then
    -- So o SQLSTATE vai ao log (sem texto, sem PII).
    raise warning 'mensagens_requisicao_notificar falhou (sqlstate %)', sqlstate;
  end;
  return null;
end;
$$;

revoke all on function public.mensagens_requisicao_notificar() from public, anon, authenticated, service_role;

drop trigger if exists trg_mensagens_requisicao_notificar on public.mensagens_requisicao;
create trigger trg_mensagens_requisicao_notificar
  after insert on public.mensagens_requisicao
  for each row execute function public.mensagens_requisicao_notificar();
alter table public.mensagens_requisicao enable always trigger trg_mensagens_requisicao_notificar;

-- ---------------------------------------------------------------------------
-- Autoverificacao
-- ---------------------------------------------------------------------------
do $$
declare
  v_oid oid := to_regprocedure('public.mensagens_requisicao_notificar()');
begin
  if to_regclass('public.ux_notificacoes_mensagem_nao_lida') is null
     or to_regclass('public.ux_notificacoes_dedupe') is null then
    raise exception 'Indices de deduplicacao das notificacoes ausentes.';
  end if;
  if not exists (select 1 from pg_trigger where tgrelid = 'public.mensagens_requisicao'::regclass
                    and tgname = 'trg_mensagens_requisicao_notificar' and tgenabled = 'A') then
    raise exception 'trg_mensagens_requisicao_notificar ausente ou nao esta em ENABLE ALWAYS.';
  end if;
  if not (select prosecdef and 'search_path=""' = any (proconfig) from pg_proc where oid = v_oid)
     or has_function_privilege('anon', v_oid, 'execute') or has_function_privilege('authenticated', v_oid, 'execute')
     or has_function_privilege('service_role', v_oid, 'execute') then
    raise exception 'mensagens_requisicao_notificar() com atributos ou grants divergentes.';
  end if;
end
$$;

notify pgrst, 'reload schema';
