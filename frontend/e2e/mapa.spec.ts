import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test';
import { mockarApi, type Opcoes } from './mock-api';
import { mockarMotorista } from './mock-motorista';
import { AVISO_TEXTO, FORUM, ROTULO_POSICAO, SEDE, mockarMapa, type OpcoesMapa } from './mock-mapa';

// WebGL2 por software: o Chromium sem GPU não o liga mais sozinho.
test.use({
  launchOptions: { args: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader'] },
});

const POSICAO = { latitude: -10.18432, longitude: -48.33361, accuracy: 15 };
const ID = '33333333-3333-4333-8333-333333333330';
const ID_VIAGEM = '44444444-4444-4444-8444-444444444442';
const ATRIBUICAO =
  'OpenFreeMap, © OpenMapTiles, © OpenStreetMap contributors, openrouteservice by HeiGIT';

type MockMapa = Awaited<ReturnType<typeof mockarMapa>>;
let mapaAtual: MockMapa | null = null;

test.beforeEach(() => {
  mapaAtual = null;
});
test.afterEach(() => {
  // Nenhum tile, glifo ou outro host externo real pode ter sido pedido.
  expect(mapaAtual?.externos ?? []).toEqual([]);
});

async function entrar(page: Page, email = 'solicitante@exemplo.com') {
  await page.goto('/login');
  await page.getByLabel('E-mail').fill(email);
  await page.getByLabel('Senha', { exact: true }).fill('senha-correta');
  await page.getByRole('button', { name: 'Entrar' }).click();
}

async function abrirNova(page: Page, opcoesMapa: OpcoesMapa = {}, opcoes: Opcoes = {}) {
  const api = await mockarApi(page, { trajetoMapa: true, ...opcoes });
  const mapa = await mockarMapa(page, opcoesMapa);
  mapaAtual = mapa;
  await entrar(page);
  await page.getByRole('link', { name: 'Nova requisição' }).click();
  await expect(page.getByRole('button', { name: 'Enviar requisição' })).toBeVisible();
  return { api, mapa };
}

async function concederPosicao(context: BrowserContext) {
  await context.grantPermissions(['geolocation']);
  await context.setGeolocation(POSICAO);
}

const camada = (page: Page, nome: 'Destino' | 'Origem' = 'Destino') =>
  page.getByRole('dialog', { name: nome });
const escolherDestino = (page: Page) => page.getByRole('button', { name: 'Escolher destino' });

async function buscar(alvo: Locator, texto: string) {
  await alvo.getByRole('textbox').fill(texto);
  await alvo.getByRole('button', { name: 'Buscar', exact: true }).click();
}

async function usarForum(page: Page) {
  await escolherDestino(page).click();
  const c = camada(page);
  // Fechar a camada descarta a leitura em curso: espera a origem.
  await expect(c.getByText(`Saindo de ${ROTULO_POSICAO}`)).toBeVisible();
  await buscar(c, 'Fórum Federal');
  await c.getByRole('button', { name: FORUM.rotulo }).click();
  await c.getByRole('button', { name: 'Usar este destino' }).click();
  await expect(c).toHaveCount(0);
}

async function preencherResto(page: Page) {
  await page.getByLabel('Veículo', { exact: true }).selectOption({ index: 1 });
  await page.getByRole('button', { name: /Escolha o dia e o horário/ }).click();
  await page.getByRole('dialog').getByRole('button', { name: 'Confirmar' }).click();
}

test('recurso desligado: campo de texto como hoje e nenhuma consulta do mapa', async ({ page }) => {
  const { api, mapa } = await abrirNova(page, {}, { trajetoMapa: false });
  await expect(page.locator('textarea#trajeto')).toBeVisible();
  await expect(escolherDestino(page)).toHaveCount(0);
  await preencherResto(page);
  await page.getByLabel('Trajeto').fill('Sede -> Fórum');
  await page.getByRole('button', { name: 'Enviar requisição' }).click();
  await expect(page).toHaveURL(/\/requisicoes\/detalhe\?id=/);
  expect(api.corpos[0]).toMatchObject({ trajeto: 'Sede -> Fórum' });
  expect(api.corpos[0]).not.toHaveProperty('trajeto_mapa');
  expect([...mapa.configs, ...mapa.estilos]).toEqual([]);
});

test('localização concedida: origem automática, busca, rota e envio só com os dois pontos', async ({
  page,
  context,
}) => {
  await concederPosicao(context);
  const { api, mapa } = await abrirNova(page);
  // A posição só é lida ao abrir o seletor.
  expect(mapa.reversos).toEqual([]);

  await escolherDestino(page).click();
  const c = camada(page);
  await expect(c.getByText(`Saindo de ${ROTULO_POSICAO}`)).toBeVisible();
  expect(mapa.reversos).toEqual([{ latitude: POSICAO.latitude, longitude: POSICAO.longitude }]);

  await buscar(c, 'Fórum Federal');
  // A posição orienta a busca só de forma aproximada.
  expect(mapa.buscas).toEqual([
    { q: 'Fórum Federal', foco: { latitude: -10.18, longitude: -48.33 } },
  ]);
  const resultado = c.getByRole('button', { name: FORUM.rotulo });
  await resultado.click();
  await expect(resultado).toHaveAttribute('aria-pressed', 'true');
  await expect(c.getByText('12,4 km · 22 min')).toBeVisible();
  await c.getByRole('button', { name: 'Usar este destino' }).click();

  await expect(page.getByText('Preenchido pelo mapa')).toBeVisible();
  await expect(page.getByText('12,4 km')).toBeVisible();
  await expect(page.getByText(ATRIBUICAO).first()).toBeVisible();
  expect(mapa.rotas).toHaveLength(1); // confirmar não recalcula

  await preencherResto(page);
  await page.getByRole('button', { name: 'Enviar requisição' }).click();
  await expect(page).toHaveURL(/\/requisicoes\/detalhe\?id=/);
  const corpo = api.corpos[0] as Record<string, unknown>;
  expect(corpo.trajeto_mapa).toEqual({
    origem: {
      rotulo: ROTULO_POSICAO,
      latitude: POSICAO.latitude,
      longitude: POSICAO.longitude,
    },
    destino: FORUM,
  });
  expect(corpo).not.toHaveProperty('trajeto');
  expect(JSON.stringify(corpo)).not.toMatch(/distancia|duracao|geometria/);

  // Nada de coordenadas em storage ou URL.
  const guardado = await page.evaluate(
    () => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }),
  );
  expect(guardado + page.url()).not.toMatch(/-?10\.18|48\.33/);
});

test('localização negada: mostra como resolver e a origem sai pela busca', async ({ page }) => {
  const { mapa } = await abrirNova(page);
  await escolherDestino(page).click();
  await expect(camada(page).getByText(/A localização está bloqueada/)).toBeVisible();
  await camada(page).getByRole('button', { name: 'Definir origem' }).click();

  const o = camada(page, 'Origem');
  await buscar(o, 'Justiça');
  expect(mapa.buscas).toEqual([{ q: 'Justiça' }]); // sem posição, sem foco
  await o.getByRole('button', { name: /Justiça Federal/ }).click();
  await o.getByRole('button', { name: 'Usar esta origem' }).click();
  // Volta ao destino, com a origem definida.
  await expect(camada(page).getByText(/Saindo de Justiça Federal/)).toBeVisible();
  expect(mapa.reversos).toEqual([]);
});

test('localização negada com sede configurada: a sede é a reserva', async ({ page }) => {
  await abrirNova(page, { origemPadrao: SEDE });
  await escolherDestino(page).click();
  await expect(camada(page).getByText(`Saindo de ${SEDE.rotulo}`)).toBeVisible();
  await expect(camada(page).getByText(/a origem sugerida é a sede/)).toBeVisible();
});

test('Esc e Voltar do aparelho fecham a camada sem perder o formulário', async ({ page }) => {
  await abrirNova(page);
  await page.getByLabel(/Observação/).fill('Levar processos');
  const url = page.url();

  await escolherDestino(page).click();
  await expect(camada(page)).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(camada(page)).toHaveCount(0);
  await expect(escolherDestino(page)).toBeFocused();

  await escolherDestino(page).click();
  await expect(camada(page)).toBeVisible();
  await page.goBack();
  await expect(camada(page)).toHaveCount(0);
  expect(page.url()).toBe(url);
  await expect(page.getByLabel(/Observação/)).toHaveValue('Levar processos');
});

test('reabrir antes do popstate do próprio fechar mantém a camada aberta', async ({ page }) => {
  await abrirNova(page);
  const url = page.url();
  await escolherDestino(page).click();
  await expect(camada(page)).toBeVisible();

  await page.evaluate(async () => {
    const popstate = new Promise<void>((ok) =>
      window.addEventListener('popstate', () => setTimeout(ok, 100), { once: true }),
    );
    document.querySelector<HTMLElement>('dialog button[aria-label="Voltar"]')!.click();
    await null; // o React fecha a camada; o history.back() ainda está pendente
    document.querySelector<HTMLElement>('form button[aria-label="Escolher destino"]')!.click();
    await popstate;
  });
  await expect(camada(page)).toBeVisible();

  // A camada reaberta tem a própria entrada: o Voltar do aparelho a fecha sem sair da tela.
  await page.goBack();
  await expect(camada(page)).toHaveCount(0);
  expect(page.url()).toBe(url);
  await expect(page.getByRole('button', { name: 'Enviar requisição' })).toBeVisible();
});

test('fechar a camada descarta a leitura de posição em curso', async ({ page, context }) => {
  await concederPosicao(context);
  // Leitura que só responde quando o teste mandar.
  await page.addInitScript((p) => {
    const w = window as unknown as { responder?: () => void };
    navigator.geolocation.getCurrentPosition = (ok) => {
      w.responder = () => ok({ coords: p, timestamp: 0 } as unknown as GeolocationPosition);
    };
  }, POSICAO);
  const temLeitura = () => page.waitForFunction(() => 'responder' in window);
  const { mapa } = await abrirNova(page);

  await escolherDestino(page).click();
  await expect(camada(page).getByText('Obtendo sua localização...')).toBeVisible();
  await temLeitura();
  await page.keyboard.press('Escape');
  await expect(camada(page)).toHaveCount(0);
  await page.evaluate(() => {
    const w = window as unknown as { responder?: () => void };
    const responder = w.responder!;
    delete w.responder;
    responder();
  });

  // Reaberta, lê de novo; a resposta tardia não virou origem nem foco da busca.
  await escolherDestino(page).click();
  await temLeitura();
  const c = camada(page);
  await expect(c.getByText('Obtendo sua localização...')).toBeVisible();
  await buscar(c, 'Fórum');
  await expect(c.getByRole('list', { name: 'Resultados da busca' })).toBeVisible();
  expect(mapa.buscas).toEqual([{ q: 'Fórum' }]);
  expect(mapa.reversos).toEqual([]);

  await page.evaluate(() => (window as unknown as { responder: () => void }).responder());
  await expect(c.getByText(`Saindo de ${ROTULO_POSICAO}`)).toBeVisible();
  expect(mapa.reversos).toHaveLength(1);
});

test('limite de precisão vem da API: leitura imprecisa não vira origem', async ({
  page,
  context,
}) => {
  await concederPosicao(context);
  const { mapa } = await abrirNova(page, { precisaoMaxM: POSICAO.accuracy - 1 });
  await escolherDestino(page).click();
  await expect(camada(page).getByText(/Sua localização está imprecisa/)).toBeVisible();
  expect(mapa.reversos).toEqual([]);
});

test('selo "Preenchido pelo mapa" só com a rota calculada', async ({ page, context }) => {
  await concederPosicao(context);
  const mensagem = 'O serviço de mapa está indisponível no momento. Tente novamente mais tarde.';
  await abrirNova(page, { erroRota: { status: 503, codigo: 'mapa_indisponivel', mensagem } });
  await escolherDestino(page).click();
  const c = camada(page);
  await expect(c.getByText(`Saindo de ${ROTULO_POSICAO}`)).toBeVisible();
  await buscar(c, 'Fórum');
  await c.getByRole('button', { name: FORUM.rotulo }).click();
  await expect(c.getByText(mensagem)).toBeVisible();
  await c.getByRole('button', { name: 'Usar este destino' }).click();
  await expect(c).toHaveCount(0);

  // Os dois pontos estão escolhidos, mas sem rota não há selo.
  await expect(page.getByRole('button', { name: 'Alterar destino' })).toBeVisible();
  await expect(page.getByText(mensagem)).toBeVisible();
  await expect(page.getByText('Preenchido pelo mapa')).toHaveCount(0);
  await page.getByRole('button', { name: 'Tentar de novo' }).click();
  await expect(page.getByText('Preenchido pelo mapa')).toBeVisible();
});

test('foco preso na camada: Tab nunca chega ao formulário', async ({ page }) => {
  await abrirNova(page);
  await escolherDestino(page).click();
  await expect(camada(page)).toBeVisible();
  for (let i = 0; i < 20; i++) {
    await page.keyboard.press('Tab');
    const fora = await page.evaluate(() => {
      const a = document.activeElement;
      return a !== null && a !== document.body && a.closest('dialog') === null;
    });
    expect(fora).toBe(false);
  }
});

test('toque no mapa ajusta o destino pelo reverso', async ({ page }) => {
  const { mapa } = await abrirNova(page, { rotuloReverso: 'Avenida JK, Centro, Palmas' });
  await escolherDestino(page).click();
  const c = camada(page);
  const regiao = c.getByRole('region', { name: 'Mapa do destino' });
  await expect(regiao).toHaveAttribute('data-estado-mapa', 'pronto');
  await regiao.scrollIntoViewIfNeeded();
  await regiao.locator('canvas').click({ position: { x: 100, y: 100 } });
  await expect(c.getByText('Selecionado: Avenida JK, Centro, Palmas')).toBeVisible();
  expect(mapa.reversos).toHaveLength(1);
  await expect(c.getByRole('button', { name: 'Usar este destino' })).toBeEnabled();
});

test('ponto tocado sem endereço conhecido não vira destino', async ({ page }) => {
  await abrirNova(page, { rotuloReverso: null });
  await escolherDestino(page).click();
  const c = camada(page);
  const regiao = c.getByRole('region', { name: 'Mapa do destino' });
  await expect(regiao).toHaveAttribute('data-estado-mapa', 'pronto');
  await regiao.locator('canvas').click({ position: { x: 100, y: 100 } });
  await expect(c.getByText(/não tem endereço conhecido/)).toBeVisible();
  await expect(c.getByRole('button', { name: 'Usar este destino' })).toBeDisabled();
});

test('sem o mapa de fundo, busca e lista bastam', async ({ page, context }) => {
  await concederPosicao(context);
  await abrirNova(page, { estiloFora: true });
  await escolherDestino(page).click();
  const c = camada(page);
  await expect(c.getByText(/Use a busca e a lista acima/)).toBeVisible();
  await buscar(c, 'Fórum');
  await c.getByRole('button', { name: FORUM.rotulo }).click();
  await expect(c.getByText('12,4 km · 22 min')).toBeVisible();
  await expect(c.getByText(ATRIBUICAO).first()).toBeVisible();
  await c.getByRole('button', { name: 'Usar este destino' }).click();
  await expect(page.getByText('Preenchido pelo mapa')).toBeVisible();
});

test('busca vazia avisa; consulta em curso oferece tentar de novo', async ({ page }) => {
  const mensagem = 'Já existe uma consulta em andamento. Tente novamente em instantes.';
  const { mapa } = await abrirNova(page, {
    itens: [],
    erroBusca: { status: 429, codigo: 'consulta_em_curso', mensagem },
  });
  await escolherDestino(page).click();
  const c = camada(page);
  await buscar(c, 'Lugar nenhum');
  await expect(c.getByText(mensagem)).toBeVisible();
  await c.getByRole('button', { name: 'Tentar de novo' }).click();
  await expect(
    c.getByText('Nenhum local encontrado. Tente outro nome ou toque no mapa.'),
  ).toBeVisible();
  expect(mapa.buscas).toHaveLength(2);
});

test('422 na rota: mensagem da API e o destino não é aceito', async ({ page, context }) => {
  await concederPosicao(context);
  const mensagem = 'Não há rota entre os pontos escolhidos.';
  await abrirNova(page, { erroRota: { status: 422, codigo: 'rota_nao_encontrada', mensagem } });
  await escolherDestino(page).click();
  const c = camada(page);
  await buscar(c, 'Fórum');
  await c.getByRole('button', { name: FORUM.rotulo }).click();
  await expect(c.getByText(mensagem)).toBeVisible();
  await expect(c.getByRole('button', { name: 'Usar este destino' })).toBeDisabled();
});

test('mapa indisponível na configuração: campo de texto com aviso, enviado sem pontos', async ({
  page,
}) => {
  const { api } = await abrirNova(page, { textoLivre: true });
  await expect(page.getByText(AVISO_TEXTO)).toBeVisible();
  await page.getByLabel('Descrição do trajeto').fill('Sede até o Fórum');
  await preencherResto(page);
  await page.getByRole('button', { name: 'Enviar requisição' }).click();
  await expect(page).toHaveURL(/\/requisicoes\/detalhe\?id=/);
  expect(api.corpos[0]).toMatchObject({ trajeto: 'Sede até o Fórum' });
  expect(api.corpos[0]).not.toHaveProperty('trajeto_mapa');
});

test('trajeto_texto_necessario: mostra o texto e reenvia com os pontos', async ({
  page,
  context,
}) => {
  await concederPosicao(context);
  const { api } = await abrirNova(
    page,
    {},
    {
      erroCriacao: {
        status: 503,
        codigo: 'trajeto_texto_necessario',
        mensagem: 'Mensagem da API: descreva o trajeto.',
      },
    },
  );
  await usarForum(page);
  await preencherResto(page);
  await expect(page.getByLabel('Descrição do trajeto')).toHaveCount(0);
  await page.getByRole('button', { name: 'Enviar requisição' }).click();
  await expect(page.getByText('Mensagem da API: descreva o trajeto.')).toBeVisible();
  await page.getByLabel('Descrição do trajeto').fill('Sede até o Fórum');
  await page.getByRole('button', { name: 'Enviar requisição' }).click();
  await expect.poll(() => api.corpos.length).toBe(2);
  expect(api.corpos[1]).toMatchObject({
    trajeto: 'Sede até o Fórum',
    trajeto_mapa: { destino: FORUM },
  });
});

test('alvos de toque de 44 px ou mais no formulário e na camada', async ({ page }) => {
  await abrirNova(page);
  const conferir = async (alvos: Locator) => {
    for (const b of await alvos.all()) {
      const c = await b.boundingBox();
      if (!c) continue;
      const nome = (await b.getAttribute('aria-label')) ?? (await b.textContent());
      expect(c.height, `altura de ${nome}`).toBeGreaterThanOrEqual(44);
      expect(c.width, `largura de ${nome}`).toBeGreaterThanOrEqual(44);
    }
  };
  await conferir(page.locator('form').getByRole('button'));
  await escolherDestino(page).click();
  const c = camada(page);
  await buscar(c, 'Fórum');
  await expect(c.getByRole('list', { name: 'Resultados da busca' })).toBeVisible();
  await expect(c.getByRole('button', { name: 'Aproximar o mapa' })).toBeVisible();
  await conferir(c.getByRole('button'));
  await conferir(c.getByRole('textbox'));
});

test('detalhe: o mapa só carrega ao tocar em "Ver mapa"', async ({ page }) => {
  await mockarApi(page, {
    trajetoMapa: true,
    sementes: [{ status: 'autorizada' }],
    acoesExtras: ['ver_trajeto_mapa'],
  });
  const mapa = await mockarMapa(page);
  mapaAtual = mapa;
  await entrar(page);
  await expect(page).toHaveURL(/\/requisicoes$/);
  expect(mapa.detalhes).toEqual([]); // nunca na lista
  await page.goto(`/requisicoes/detalhe?id=${ID}`);
  const secao = page.getByRole('region', { name: 'Trajeto no mapa', exact: true });
  await expect(secao.getByText('12,4 km')).toBeVisible();
  await expect(secao.getByText('22 min')).toBeVisible();
  await expect(secao.getByText(ATRIBUICAO)).toBeVisible();
  for (const [nome, url] of [
    ['OpenFreeMap', 'https://openfreemap.org'],
    ['© OpenMapTiles', 'https://openmaptiles.org'],
    ['© OpenStreetMap contributors', 'https://www.openstreetmap.org/copyright'],
    ['openrouteservice by HeiGIT', 'https://openrouteservice.org'],
  ] as const) {
    const link = secao.getByRole('link', { name: nome, exact: true });
    await expect(link).toHaveAttribute('href', url);
    await expect(link).toHaveAttribute('target', '_blank');
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect(mapa.estilos).toEqual([]);

  // Link externo (só abre ao toque) com o destino e mais nada da requisição.
  const google = secao.getByRole('link', { name: 'Abrir no Google Maps' });
  const href = new URL((await google.getAttribute('href'))!);
  expect(href.origin + href.pathname).toBe('https://www.google.com/maps/dir/');
  expect(Object.fromEntries(href.searchParams)).toEqual({
    api: '1',
    destination: `${FORUM.latitude},${FORUM.longitude}`,
    travelmode: 'driving',
  });
  await expect(google).toHaveAttribute('target', '_blank');
  await expect(google).toHaveAttribute('rel', 'noopener noreferrer');
  expect((await google.boundingBox())!.height).toBeGreaterThanOrEqual(44);

  await secao.getByRole('button', { name: 'Ver mapa' }).click();
  await expect(secao.getByRole('region', { name: 'Mapa do trajeto' })).toHaveAttribute(
    'data-estado-mapa',
    'pronto',
  );
  expect(mapa.estilos).toHaveLength(1);
  expect(mapa.detalhes).toEqual([`/api/requisicoes/${ID}/trajeto-mapa`]);
});

test('detalhe sem a ação da API: nenhuma seção nem consulta', async ({ page }) => {
  await mockarApi(page, { trajetoMapa: true, sementes: [{ status: 'autorizada' }] });
  const mapa = await mockarMapa(page);
  mapaAtual = mapa;
  await entrar(page);
  await expect(page).toHaveURL(/\/requisicoes$/);
  await page.goto(`/requisicoes/detalhe?id=${ID}`);
  await expect(page.getByRole('heading', { name: 'Linha do tempo' })).toBeVisible();
  await expect(page.getByText('Trajeto no mapa')).toHaveCount(0);
  expect(mapa.detalhes).toEqual([]);
});

test('motorista: o detalhe da viagem mostra o trajeto quando a API permite', async ({ page }) => {
  await mockarMotorista(page, { trajetoMapa: true });
  const mapa = await mockarMapa(page);
  mapaAtual = mapa;
  await entrar(page, 'motorista@exemplo.com');
  await page.getByRole('link', { name: 'Minhas viagens' }).click();
  await expect(page.getByRole('heading', { name: 'Minhas viagens' })).toBeVisible();
  expect(mapa.detalhes).toEqual([]);
  await page.goto(`/motorista/detalhe?id=${ID_VIAGEM}`);
  await expect(page.getByRole('button', { name: 'Ver mapa' })).toBeVisible();
  await expect(page.getByText('12,4 km')).toBeVisible();
  expect(mapa.detalhes).toEqual([`/api/requisicoes/${ID_VIAGEM}/trajeto-mapa`]);
  expect(mapa.estilos).toEqual([]);
});
