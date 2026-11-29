import type { Page, Route } from '@playwright/test';

// API fake do trajeto no mapa (contrato: backend/app/rotas/mapa.py). As regras são do backend; aqui
// só repetimos respostas prontas. Nenhum host externo é acessado: o estilo do mapa é vazio e
// qualquer outro pedido externo é abortado e registrado em `externos`.

export const SEDE = { rotulo: 'Sede, Palmas', latitude: -10.18, longitude: -48.33 };
export const FORUM = { rotulo: 'Fórum Federal, Palmas, TO', latitude: -10.2, longitude: -48.34 };
export const JUSTICA = {
  rotulo: 'Justiça Federal, Palmas, TO',
  latitude: -10.21,
  longitude: -48.35,
};
export const ROTULO_POSICAO = 'Rua das Flores, Centro, Palmas';

// Dois pontos (-10,18; -48,33) e (-10,2; -48,34), codificados com 5 casas.
export const GEOMETRIA = '~gc}@nm~eH~{Bn}@';
const ROTA = {
  distancia_m: 12400,
  duracao_s: 1320,
  distancia_texto: '12,4 km',
  duracao_texto: '22 min',
  geometria: GEOMETRIA,
};
export const AVISO_TEXTO =
  'O serviço de mapa está indisponível no momento. Descreva o trajeto no campo de texto para continuar.';

type ErroApi = { status: number; codigo: string; mensagem: string };

export interface OpcoesMapa {
  origemPadrao?: typeof SEDE | null;
  textoLivre?: boolean;
  precisaoMaxM?: number;
  itens?: (typeof SEDE)[];
  /** Rótulo do reverso (null = ponto sem endereço conhecido). */
  rotuloReverso?: string | null;
  /** Falham só na primeira chamada. */
  erroBusca?: ErroApi;
  erroRota?: ErroApi;
  erroDetalhe?: ErroApi;
  /** O estilo do mapa de fundo não carrega. */
  estiloFora?: boolean;
}

export async function mockarMapa(page: Page, opcoes: OpcoesMapa = {}) {
  const externos: string[] = [];
  const estilos: string[] = [];
  const buscas: Record<string, unknown>[] = [];
  const reversos: Record<string, unknown>[] = [];
  const rotas: Record<string, unknown>[] = [];
  const detalhes: string[] = [];
  const configs: string[] = [];
  const pendentes = { busca: opcoes.erroBusca, rota: opcoes.erroRota };

  await page.route(
    (url) =>
      /^https?:$/.test(url.protocol) &&
      url.hostname !== '127.0.0.1' &&
      url.hostname !== 'exemplo.supabase.co',
    (route) => {
      externos.push(route.request().url());
      return route.abort();
    },
  );
  await page.route('https://tiles.openfreemap.org/styles/liberty', (route) => {
    estilos.push(route.request().url());
    return opcoes.estiloFora
      ? route.abort()
      : route.fulfill({
          headers: { 'Access-Control-Allow-Origin': '*' },
          json: { version: 8, sources: {}, layers: [] },
        });
  });

  const corpo = (route: Route) => route.request().postDataJSON() as Record<string, unknown>;
  const erro = (route: Route, e: ErroApi) =>
    route.fulfill({
      status: e.status,
      json: { erro: { codigo: e.codigo, mensagem: e.mensagem } },
    });

  await page.route('**/api/mapa/config', (route) => {
    configs.push(route.request().url());
    return route.fulfill({
      json: {
        origem_padrao: opcoes.origemPadrao ?? null,
        limites: {
          consulta_min: 3,
          consulta_max: 150,
          resultados_max: 5,
          rotulo_max: 150,
          distancia_max_km: 500,
          precisao_max_m: opcoes.precisaoMaxM ?? 1000,
        },
        texto_livre_permitido: opcoes.textoLivre === true,
      },
    });
  });
  await page.route('**/api/mapa/buscar', (route) => {
    buscas.push(corpo(route));
    const e = pendentes.busca;
    if (e) {
      pendentes.busca = undefined;
      return erro(route, e);
    }
    return route.fulfill({ json: { itens: opcoes.itens ?? [FORUM, JUSTICA] } });
  });
  await page.route('**/api/mapa/reverter', (route) => {
    reversos.push(corpo(route));
    return route.fulfill({
      json: {
        rotulo: opcoes.rotuloReverso === undefined ? ROTULO_POSICAO : opcoes.rotuloReverso,
      },
    });
  });
  await page.route('**/api/mapa/rota', (route) => {
    rotas.push(corpo(route));
    const e = pendentes.rota;
    if (e) {
      pendentes.rota = undefined;
      return erro(route, e);
    }
    return route.fulfill({ json: ROTA });
  });
  await page.route('**/api/requisicoes/*/trajeto-mapa', (route) => {
    detalhes.push(new URL(route.request().url()).pathname);
    if (opcoes.erroDetalhe) return erro(route, opcoes.erroDetalhe);
    return route.fulfill({
      json: { ...ROTA, origem: SEDE, destino: FORUM, provedor: 'openrouteservice' },
    });
  });

  return { externos, estilos, buscas, reversos, rotas, detalhes, configs };
}
