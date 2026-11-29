'use client';

import * as React from 'react';
import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import { api } from '@/lib/api';
import { useCarga } from '@/lib/use-carga';
import { useAcao } from '@/lib/use-acao';
import { AppShell } from '@/components/app-shell';
import { DadosViagem } from '@/components/cartao-viagem';
import { BotoesAcao } from '@/components/cartao-requisicao';
import { LinhaDoTempo } from '@/components/linha-do-tempo';
import { TrajetoMapaSecao } from '@/components/mapa/trajeto-detalhe';
import { DialogoKmAlto } from '@/components/dialogo-km-alto';
import { Alerta } from '@/components/ui/alert';
import { Spinner } from '@/components/ui/spinner';
import { StatusChip } from '@/components/ui/status-chip';

function Detalhe({ id }: { id: string }) {
  const viagem = useCarga(() => api.viagemMotorista(id), id, { recursos: ['requisicoes'] });
  const acao = useAcao(async () => {
    await viagem.recarregar();
  });

  if (viagem.carregando) {
    return (
      <p role="status" className="flex items-center gap-2 text-texto-2">
        <Spinner />
        Carregando...
      </p>
    );
  }
  const v = viagem.dados;
  if (!v) return <Alerta>{viagem.erro ?? 'Viagem não encontrada.'}</Alerta>;

  return (
    <>
      {viagem.erro ? <Alerta className="mb-4">{viagem.erro}</Alerta> : null}
      {acao.erro ? <Alerta className="mb-4">{acao.erro}</Alerta> : null}
      <DialogoKmAlto confirmacao={acao.confirmacaoKm} />

      <section aria-label="Resumo" className="rounded-xl border border-borda bg-white p-4">
        <div className="flex items-center justify-between gap-3">
          <p className="min-w-0 font-medium break-words text-texto-2">
            {v.veiculo_descricao ?? 'Veículo'}
          </p>
          <StatusChip status={v.status} />
        </div>
        <p className="mt-2 text-xl font-semibold break-words">{v.trajeto}</p>
        <p className="mt-2 text-texto-2">
          Solicitante: {v.nome_solicitante} · {v.unidade}
        </p>
        <DadosViagem viagem={v} />
        {v.observacao ? <p className="mt-2 break-words">Obs.: {v.observacao}</p> : null}
      </section>

      {v.acoes_permitidas.includes('ver_trajeto_mapa') ? (
        <TrajetoMapaSecao requisicaoId={v.id} />
      ) : null}

      <h2 className="mt-6 mb-2 font-medium text-texto-2">Acompanhamento da viagem</h2>
      <section
        aria-label="Acompanhamento da viagem"
        className="rounded-xl border border-borda bg-white p-4"
      >
        <LinhaDoTempo linhaDoTempo={v.linha_do_tempo} variante="completa" />
      </section>

      <BotoesAcao
        req={v}
        ocupado={acao.ocupado}
        acaoEmAndamento={acao.emAndamento?.id === v.id ? acao.emAndamento.acao : null}
        onAcao={(rq, a, c) => acao.executar(rq, a, c)}
        aoRegistrarChecklist={viagem.recarregar}
      />
    </>
  );
}

function PorId() {
  const id = useSearchParams().get('id');
  return id ? <Detalhe id={id} /> : <Alerta>Viagem não informada.</Alerta>;
}

export default function DetalheViagem() {
  return (
    <AppShell titulo="Viagem" voltarPara="/motorista">
      <Suspense fallback={null}>
        <PorId />
      </Suspense>
    </AppShell>
  );
}
