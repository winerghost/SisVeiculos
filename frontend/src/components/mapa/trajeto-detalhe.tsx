'use client';

import * as React from 'react';
import { ExternalLink, Map as IconeMapa } from 'lucide-react';
import { mapa } from '@/lib/api';
import { useAuth } from '@/lib/auth';
import { linkGoogleMaps } from '@/lib/mapa';
import type { TrajetoMapa } from '@/lib/tipos';
import { Alerta } from '@/components/ui/alert';
import { Button } from '@/components/ui/button';
import { AtribuicaoMapa, Estimativas, Mapa } from './mapa';

/**
 * Trajeto no mapa do detalhe (mockup 83). Quem monta a seção só o faz com `ver_trajeto_mapa` em
 * acoes_permitidas. O mapa de fundo (terceiro) só é carregado quando a pessoa toca em "Ver mapa".
 */
export function TrajetoMapaSecao({ requisicaoId }: { requisicaoId: string }) {
  const { tratarErro } = useAuth();
  const [trajeto, setTrajeto] = React.useState<TrajetoMapa | null>(null);
  const [erro, setErro] = React.useState<string | null>(null);
  const [aberto, setAberto] = React.useState(false);

  React.useEffect(() => {
    let ativo = true;
    mapa
      .doDetalhe(requisicaoId)
      .then((r) => {
        if (!ativo) return;
        setTrajeto(r);
        setErro(null);
      })
      .catch((e: unknown) => {
        if (ativo) setErro(tratarErro(e));
      });
    return () => {
      ativo = false;
    };
  }, [requisicaoId, tratarErro]);

  if (erro) return <Alerta className="mt-6">{erro}</Alerta>;
  if (!trajeto) return null;
  return (
    <>
      <h2 className="mt-6 mb-2 font-medium text-texto-2">Trajeto no mapa</h2>
      <section aria-label="Trajeto no mapa" className="rounded-xl border border-borda bg-white p-4">
        {aberto ? (
          <Mapa
            rotulo="Mapa do trajeto"
            origem={trajeto.origem}
            destino={trajeto.destino}
            geometria={trajeto.geometria}
          />
        ) : (
          <>
            <Button
              type="button"
              variante="contorno"
              tamanho="cheio"
              aria-describedby="aviso-mapa-detalhe"
              onClick={() => setAberto(true)}
            >
              <IconeMapa aria-hidden className="size-5" /> Ver mapa
            </Button>
            <p id="aviso-mapa-detalhe" className="mt-1 text-sm text-texto-2">
              O mapa de fundo é carregado do OpenFreeMap, que recebe o IP do aparelho e a área
              vista.
            </p>
          </>
        )}
        <AtribuicaoMapa />
        <dl className="mt-3 flex flex-col gap-2">
          <div>
            <dt className="text-sm text-texto-2">Origem</dt>
            <dd className="break-words">{trajeto.origem.rotulo}</dd>
          </div>
          <div>
            <dt className="text-sm text-texto-2">Destino</dt>
            <dd className="break-words">{trajeto.destino.rotulo}</dd>
          </div>
        </dl>
        <Estimativas
          distancia={trajeto.distancia_texto}
          duracao={trajeto.duracao_texto}
          rotuloDistancia="Distância estimada"
        />
        <Button asChild variante="contorno" tamanho="cheio" className="mt-3">
          <a
            href={linkGoogleMaps(trajeto.destino)}
            target="_blank"
            rel="noopener noreferrer"
            aria-describedby="aviso-google-maps"
          >
            <ExternalLink aria-hidden className="size-5" /> Abrir no Google Maps
          </a>
        </Button>
        <p id="aviso-google-maps" className="mt-1 text-sm text-texto-2">
          Abre em outra aba ou no aplicativo. O Google recebe o local de destino.
        </p>
        <p className="mt-3 text-sm text-texto-2">
          Visível só para quem já pode ver esta requisição. As coordenadas não aparecem no
          calendário, nos relatórios nem na imagem compartilhada.
        </p>
      </section>
    </>
  );
}
