'use client';

import dynamic from 'next/dynamic';
import { ATRIBUICAO_MAPA } from '@/lib/mapa';

/** Mapa sob demanda: código, CSS e biblioteca só são baixados quando o mapa aparece. */
export const Mapa = dynamic(() => import('./mapa-base'), {
  ssr: false,
  loading: () => (
    <p
      role="status"
      className="flex h-64 items-center justify-center rounded-padrao border border-borda bg-[#e9eef3] text-texto-2"
    >
      Carregando o mapa...
    </p>
  ),
});

/** Sempre visível junto do mapa e da lista de resultados (licença dos dados). */
export function AtribuicaoMapa() {
  return <p className="mt-1 text-xs text-texto-2">{ATRIBUICAO_MAPA}</p>;
}

/** Distância e tempo como vieram da API. */
export function Estimativas({
  distancia,
  duracao,
  rotuloDistancia = 'Distância',
}: {
  distancia: string;
  duracao: string;
  rotuloDistancia?: string;
}) {
  return (
    <dl className="mt-3 grid grid-cols-2 gap-3">
      <div className="rounded-padrao bg-fundo p-3">
        <dt className="text-sm text-texto-2">{rotuloDistancia}</dt>
        <dd className="text-xl font-semibold text-primaria">{distancia}</dd>
      </div>
      <div className="rounded-padrao bg-fundo p-3">
        <dt className="text-sm text-texto-2">Tempo estimado</dt>
        <dd className="text-xl font-semibold text-primaria">{duracao}</dd>
      </div>
    </dl>
  );
}
