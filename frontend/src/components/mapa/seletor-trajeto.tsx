'use client';

import * as React from 'react';
import { CircleDot, MapPin } from 'lucide-react';
import { Alerta } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { Chip } from '@/components/ui/chip';
import { Textarea } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Spinner } from '@/components/ui/spinner';
import type { LocalMapa } from '@/lib/tipos';
import { AtribuicaoMapa, Estimativas, Mapa } from './mapa';
import type { Papel } from './escolher-local';
import type { EstadoTrajeto } from './use-trajeto';

/** Aviso usado quando a API só informou `texto_livre_permitido` (sem mensagem própria). */
const AVISO_TEXTO =
  'O serviço de mapa está indisponível no momento. Descreva o trajeto no campo de texto para continuar.';

function Linha({
  icone,
  nome,
  local,
  vazio,
  rotuloBotao,
  aoAlterar,
}: {
  icone: React.ReactNode;
  nome: string;
  local: LocalMapa | null;
  vazio: string;
  rotuloBotao: string;
  aoAlterar: () => void;
}) {
  return (
    <div className="flex items-center gap-3">
      {icone}
      <div className="min-w-0 flex-1">
        <p className="text-sm text-texto-2">{nome}</p>
        <p className={local ? 'break-words' : 'text-texto-2'}>{local ? local.rotulo : vazio}</p>
      </div>
      <Button type="button" variante="link" aria-label={rotuloBotao} onClick={aoAlterar}>
        {local ? 'Alterar' : 'Escolher'}
      </Button>
    </div>
  );
}

/** Bloco Trajeto do formulário com o recurso ligado (mockup 81). */
export function SeletorTrajeto({
  t,
  camadaAberta,
  aoAbrir,
  texto,
  aoMudarTexto,
}: {
  t: EstadoTrajeto;
  /** Com a camada aberta, o mapa do formulário sai (um mapa por vez). */
  camadaAberta: boolean;
  aoAbrir: (papel: Papel) => void;
  texto: string;
  aoMudarTexto: (v: string) => void;
}) {
  const { rota } = t;
  return (
    <div>
      <div className="mb-1 flex min-h-8 items-center justify-between gap-2">
        <h2 id="rotulo-trajeto" className="font-medium">
          Trajeto
        </h2>
        {!camadaAberta && rota.rota && t.origem && t.destino ? (
          <Chip tom="sucesso">Preenchido pelo mapa</Chip>
        ) : null}
      </div>
      <section
        aria-labelledby="rotulo-trajeto"
        className="flex flex-col gap-3 rounded-xl border border-borda bg-white p-4"
      >
        <Linha
          icone={<CircleDot aria-hidden className="size-5 shrink-0 text-primaria" />}
          nome="Origem"
          local={t.origem}
          vazio="A partir da sua localização"
          rotuloBotao={t.origem ? 'Alterar origem' : 'Escolher origem'}
          aoAlterar={() => aoAbrir('origem')}
        />
        <Linha
          icone={<MapPin aria-hidden className="size-5 shrink-0 text-erro" />}
          nome="Destino"
          local={t.destino}
          vazio="Ainda não escolhido"
          rotuloBotao={t.destino ? 'Alterar destino' : 'Escolher destino'}
          aoAlterar={() => aoAbrir('destino')}
        />
        {!camadaAberta && rota.calculando ? (
          <p role="status" className="flex items-center gap-2 text-texto-2">
            <Spinner /> Calculando a rota...
          </p>
        ) : null}
        {!camadaAberta && rota.erro ? (
          <div className="flex flex-col gap-2">
            <Alerta>{rota.erro.mensagem}</Alerta>
            {rota.erro.passageiro ? (
              <Button
                type="button"
                variante="contorno"
                className="self-start"
                onClick={rota.repetir}
              >
                Tentar de novo
              </Button>
            ) : null}
          </div>
        ) : null}
        {!camadaAberta && rota.rota && t.origem && t.destino ? (
          <div>
            <Mapa
              rotulo="Mapa do trajeto"
              origem={t.origem}
              destino={t.destino}
              geometria={rota.rota.geometria}
            />
            <AtribuicaoMapa />
            <Estimativas distancia={rota.rota.distancia_texto} duracao={rota.rota.duracao_texto} />
            <p className="mt-3 text-sm text-texto-2">
              O texto do trajeto é gerado pelo sistema no envio. Distância e tempo são estimativas.
            </p>
          </div>
        ) : null}
      </section>

      {t.textoLivre ? (
        <div className="mt-3">
          <p
            id="aviso-trajeto-texto"
            role="status"
            className="mb-2 rounded-padrao border border-borda-campo bg-fundo p-3"
          >
            {AVISO_TEXTO}
          </p>
          <Label htmlFor="trajeto">Descrição do trajeto</Label>
          <Textarea
            id="trajeto"
            maxLength={500}
            aria-describedby="aviso-trajeto-texto"
            value={texto}
            onChange={(e) => aoMudarTexto(e.target.value)}
            className="focus-visible:border-foco"
          />
        </div>
      ) : null}
    </div>
  );
}
