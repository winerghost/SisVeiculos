/** Apoio visual do trajeto no mapa. Nada aqui guarda ou registra coordenadas. */

export const ESTILO_MAPA = 'https://tiles.openfreemap.org/styles/liberty';

/** Texto fixo, sempre visível (nunca vem do estilo nem de terceiros). */
export const ATRIBUICAO_MAPA =
  'OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors, openrouteservice by HeiGIT';

/** Polyline codificada com 5 casas (precisão 1e5) para pares [longitude, latitude]. */
export function decodificarPolyline(texto: string): [number, number][] {
  const pontos: [number, number][] = [];
  let i = 0;
  let lat = 0;
  let lon = 0;
  const proximo = (): number | null => {
    let resultado = 0;
    let deslocamento = 0;
    while (i < texto.length) {
      const byte = texto.charCodeAt(i++) - 63;
      if (byte < 0 || byte > 63 || deslocamento > 30) return null;
      resultado |= (byte & 0x1f) << deslocamento;
      deslocamento += 5;
      if (byte < 0x20) return resultado & 1 ? ~(resultado >> 1) : resultado >> 1;
    }
    return null;
  };
  while (i < texto.length) {
    const dLat = proximo();
    const dLon = proximo();
    if (dLat === null || dLon === null) break;
    lat += dLat;
    lon += dLon;
    pontos.push([lon / 1e5, lat / 1e5]);
  }
  return pontos;
}

/** O MapLibre 6 exige WebGL2; sem ele, vale o fluxo por busca e lista. */
export function temWebGL2(): boolean {
  try {
    const gl = document.createElement('canvas').getContext('webgl2');
    gl?.getExtension('WEBGL_lose_context')?.loseContext();
    return gl !== null;
  } catch {
    return false;
  }
}

let fila: Promise<unknown> = Promise.resolve();

/** A API atende uma consulta de mapa por usuário de cada vez: aqui elas saem em sequência. */
export function emFila<T>(consulta: () => Promise<T>): Promise<T> {
  const p = fila.then(consulta);
  fila = p.catch(() => undefined);
  return p;
}
