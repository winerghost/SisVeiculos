'use client';

import * as React from 'react';
import type { GeoJSONSource, Map as MapaGL } from 'maplibre-gl';
import 'maplibre-gl/dist/maplibre-gl.css';
import { Minus, Plus } from 'lucide-react';
import { ESTILO_MAPA, decodificarPolyline, pedidoDoMapa, temWebGL2 } from '@/lib/mapa';
import type { PontoMapa } from '@/lib/tipos';
import { cn } from '@/lib/utils';

export interface PropsMapa {
  /** Nome acessível da região do mapa. */
  rotulo: string;
  origem?: PontoMapa | null;
  destino?: PontoMapa | null;
  /** Polyline codificada da API. */
  geometria?: string | null;
  /** Centro inicial quando não há pontos. */
  centro?: PontoMapa | null;
  /** Toque no mapa (só na escolha de local). */
  aoTocar?: (p: PontoMapa) => void;
  className?: string;
}

type Biblioteca = typeof import('maplibre-gl');
type Carregado = { lib: Biblioteca; mapa: MapaGL };

// Visão do Brasil quando ainda não há nenhum ponto.
const CENTRO_PADRAO: [number, number] = [-52, -15];
const TEXTOS = {
  'Map.Title': 'Mapa',
  'CooperativeGesturesHandler.WindowsHelpText': 'Use Ctrl + rolagem para aproximar o mapa',
  'CooperativeGesturesHandler.MacHelpText': 'Use ⌘ + rolagem para aproximar o mapa',
  'CooperativeGesturesHandler.MobileHelpText': 'Use dois dedos para mover o mapa',
};

function marcaOrigem(): HTMLElement {
  const el = document.createElement('div');
  el.className = 'size-5 rounded-full border-2 border-white bg-primaria shadow';
  el.setAttribute('aria-hidden', 'true');
  return el;
}

function marcaDestino(): HTMLElement {
  const el = document.createElement('div');
  el.className = 'h-10 w-8';
  el.setAttribute('aria-hidden', 'true');
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 32 40');
  svg.setAttribute('width', '32');
  svg.setAttribute('height', '40');
  const pino = document.createElementNS(ns, 'path');
  pino.setAttribute('d', 'M16 39C16 39 30 24 30 15A14 14 0 1 0 2 15C2 24 16 39 16 39Z');
  pino.setAttribute('fill', '#b3261e');
  pino.setAttribute('stroke', '#ffffff');
  pino.setAttribute('stroke-width', '2');
  const furo = document.createElementNS(ns, 'circle');
  furo.setAttribute('cx', '16');
  furo.setAttribute('cy', '15');
  furo.setAttribute('r', '5');
  furo.setAttribute('fill', '#ffffff');
  svg.append(pino, furo);
  el.append(svg);
  return el;
}

function desenharRota(mapa: MapaGL, coordenadas: [number, number][]) {
  const temRota = coordenadas.length > 1;
  const dados = {
    type: 'FeatureCollection' as const,
    features: temRota
      ? [
          {
            type: 'Feature' as const,
            properties: {},
            geometry: { type: 'LineString' as const, coordinates: coordenadas },
          },
        ]
      : [],
  };
  const fonte = mapa.getSource<GeoJSONSource>('rota');
  if (fonte) {
    void fonte.setData(dados);
    return;
  }
  if (!temRota) return;
  mapa.addSource('rota', { type: 'geojson', data: dados });
  mapa.addLayer({
    id: 'rota-borda',
    type: 'line',
    source: 'rota',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': '#ffffff', 'line-width': 9 },
  });
  mapa.addLayer({
    id: 'rota-linha',
    type: 'line',
    source: 'rota',
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': '#1a5fb4', 'line-width': 5 },
  });
}

/**
 * Mapa (MapLibre) carregado sob demanda. Só exibe: os pontos e a rota vêm da API. Sem WebGL2 ou sem
 * o mapa de fundo, mostra um aviso e a tela segue utilizável pela busca e pela lista.
 */
export default function MapaBase({
  rotulo,
  origem = null,
  destino = null,
  geometria = null,
  centro = null,
  aoTocar,
  className,
}: PropsMapa) {
  const caixa = React.useRef<HTMLDivElement>(null);
  const [estado, setEstado] = React.useState<'carregando' | 'pronto' | 'falhou'>('carregando');
  const [incompleto, setIncompleto] = React.useState(false);
  const [carregado, setCarregado] = React.useState<Carregado | null>(null);

  // Lidos só na criação ou no toque: mudá-los não recria o mapa.
  const inicio = React.useRef({ centro, comToque: aoTocar !== undefined });
  const tocar = React.useRef(aoTocar);
  React.useEffect(() => {
    tocar.current = aoTocar;
  });

  // Antes do efeito de criação: na desmontagem, os marcadores saem antes do map.remove().
  React.useEffect(() => {
    if (!carregado) return;
    const { lib, mapa } = carregado;
    const coordenadas = geometria ? decodificarPolyline(geometria) : [];
    desenharRota(mapa, coordenadas);
    const limites = new lib.LngLatBounds();
    for (const c of coordenadas) limites.extend(c);
    const marcas: InstanceType<Biblioteca['Marker']>[] = [];
    for (const [ponto, criar, ancora] of [
      [origem, marcaOrigem, 'center'],
      [destino, marcaDestino, 'bottom'],
    ] as const) {
      if (!ponto) continue;
      const lngLat: [number, number] = [ponto.longitude, ponto.latitude];
      limites.extend(lngLat);
      marcas.push(
        new lib.Marker({ element: criar(), anchor: ancora }).setLngLat(lngLat).addTo(mapa),
      );
    }
    // Com movimento reduzido o próprio MapLibre troca a animação por salto.
    if (!limites.isEmpty()) mapa.fitBounds(limites, { padding: 48, maxZoom: 15, duration: 300 });
    return () => marcas.forEach((m) => m.remove());
  }, [carregado, origem, destino, geometria]);

  React.useEffect(() => {
    let ativo = true;
    let mapa: MapaGL | null = null;
    const { centro: c, comToque } = inicio.current;
    const reduzido = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    void (async () => {
      try {
        if (!temWebGL2()) throw new Error('sem WebGL2');
        const lib = await import('maplibre-gl');
        if (!ativo || !caixa.current) return;
        // Worker da própria origem (scripts/copiar-maplibre.mjs): o CSP não aceita blob:.
        lib.setWorkerUrl(`/vendor/maplibre-gl-${lib.getVersion()}/maplibre-gl-worker.mjs`);
        const m = new lib.Map({
          container: caixa.current,
          style: ESTILO_MAPA,
          transformRequest: pedidoDoMapa,
          center: c ? [c.longitude, c.latitude] : CENTRO_PADRAO,
          zoom: c ? 12 : 3,
          attributionControl: false, // atribuição fixa, fora do mapa (AtribuicaoMapa)
          cooperativeGestures: !comToque, // no formulário e no detalhe, um dedo rola a página
          doubleClickZoom: !comToque, // toque duplo não vira duas escolhas
          dragRotate: false,
          touchPitch: false,
          fadeDuration: reduzido ? 0 : 300,
          locale: TEXTOS,
        });
        mapa = m;
        m.touchZoomRotate.disableRotation();
        m.keyboard.disableRotation();
        m.on('style.load', () => {
          if (!ativo) return;
          setCarregado({ lib, mapa: m });
          setEstado('pronto');
        });
        // Com este ouvinte o MapLibre não escreve o erro (com URL) no console.
        m.on('error', () => {
          if (!ativo) return;
          setEstado((e) => (e === 'carregando' ? 'falhou' : e));
          setIncompleto(true);
        });
        m.on('click', (e) => tocar.current?.({ latitude: e.lngLat.lat, longitude: e.lngLat.lng }));
      } catch {
        if (ativo) setEstado('falhou');
      }
    })();
    return () => {
      ativo = false;
      mapa?.remove();
    };
  }, []);

  const pronto = estado === 'pronto';
  return (
    <>
      <div
        role="region"
        aria-label={rotulo}
        data-estado-mapa={estado}
        className={cn(
          'relative h-64 overflow-hidden rounded-padrao border border-borda bg-[#e9eef3]',
          className,
        )}
      >
        <div ref={caixa} className="h-full w-full" />
        {estado !== 'pronto' ? (
          <p
            role="status"
            className="absolute inset-0 flex items-center justify-center bg-[#e9eef3] p-4 text-center text-texto-2"
          >
            {estado === 'carregando'
              ? 'Carregando o mapa...'
              : aoTocar
                ? 'Não foi possível mostrar o mapa neste aparelho. Use a busca e a lista acima.'
                : 'Não foi possível mostrar o mapa neste aparelho.'}
          </p>
        ) : null}
        {pronto && carregado ? (
          <div className="absolute right-3 bottom-3 flex flex-col overflow-hidden rounded-padrao border border-borda-campo bg-white">
            <button
              type="button"
              aria-label="Aproximar o mapa"
              onClick={() => carregado.mapa.zoomIn()}
              className="flex size-12 items-center justify-center border-b border-borda text-texto"
            >
              <Plus aria-hidden className="size-5" />
            </button>
            <button
              type="button"
              aria-label="Afastar o mapa"
              onClick={() => carregado.mapa.zoomOut()}
              className="flex size-12 items-center justify-center text-texto"
            >
              <Minus aria-hidden className="size-5" />
            </button>
          </div>
        ) : null}
      </div>
      {pronto && incompleto ? (
        <p role="status" className="mt-1 text-sm text-texto-2">
          Parte do mapa de fundo não carregou. As informações do trajeto continuam valendo.
        </p>
      ) : null}
    </>
  );
}
