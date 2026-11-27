import { expect, test, type Page } from '@playwright/test';
import { mockarApi, type Opcoes } from './mock-api';

// Diálogo de motivo ao negar/cancelar (API mockada). Só UX: quem valida o motivo é a API.
const CARTAO = 'ul.lista-animada > li';

async function entrar(page: Page, email: string, opcoes: Opcoes = {}) {
  const mock = await mockarApi(page, opcoes);
  await page.goto('/login');
  await page.getByLabel('E-mail').fill(email);
  await page.getByLabel('Senha', { exact: true }).fill('senha-correta');
  await page.getByRole('button', { name: 'Entrar' }).click();
  await page.getByRole('link', { name: 'Requisições' }).click();
  await expect(page.getByRole('heading', { name: 'Requisições', level: 1 })).toBeVisible();
  return mock;
}

async function abrirCancelar(page: Page) {
  await page.locator(CARTAO).first().getByRole('button', { name: 'Cancelar requisição' }).click();
  const dialogo = page.getByRole('dialog', { name: 'Motivo do cancelamento' });
  await expect(dialogo).toBeVisible();
  return dialogo;
}

test('campo obrigatório, limite de 500, foco no campo e Confirmar só com texto', async ({
  page,
}) => {
  const mock = await entrar(page, 'solicitante@exemplo.com', {
    sementes: [{ status: 'solicitada' }],
  });
  const dialogo = await abrirCancelar(page);
  const campo = dialogo.getByLabel('Motivo');
  await expect(campo).toBeFocused();
  await expect(campo).toHaveAttribute('required', '');
  await expect(campo).toHaveAttribute('maxlength', '500');
  const confirmar = dialogo.getByRole('button', { name: 'Confirmar' });
  await expect(confirmar).toBeDisabled();

  // Só espaços e quebras de linha: continua desabilitado.
  await campo.fill('   \n  ');
  await expect(confirmar).toBeDisabled();
  await campo.fill('Motivo válido');
  await expect(confirmar).toBeEnabled();

  // O navegador corta no limite (maxLength); a API valida de novo.
  await campo.fill('x'.repeat(600));
  await expect(campo).toHaveValue('x'.repeat(500));

  // Alvos de toque >= 44 px.
  for (const alvo of [campo, confirmar, dialogo.getByRole('button', { name: 'Voltar' })]) {
    expect((await alvo.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  }
  expect(mock.corposAcao).toEqual([]);
});

test('Esc e clique no fundo fecham só sem texto; Voltar fecha sempre', async ({ page }) => {
  const mock = await entrar(page, 'solicitante@exemplo.com', {
    sementes: [{ status: 'solicitada' }],
  });

  // Sem texto: Esc fecha.
  let dialogo = await abrirCancelar(page);
  await page.keyboard.press('Escape');
  await expect(dialogo).toBeHidden();

  // Sem texto: clique no fundo fecha.
  dialogo = await abrirCancelar(page);
  await page.mouse.click(5, 5);
  await expect(dialogo).toBeHidden();

  // Com texto: Esc (duas vezes) e clique no fundo não fecham.
  dialogo = await abrirCancelar(page);
  await dialogo.getByLabel('Motivo').fill('Texto que não pode se perder');
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await page.mouse.click(5, 5);
  await expect(dialogo).toBeVisible();
  await expect(dialogo.getByLabel('Motivo')).toHaveValue('Texto que não pode se perder');

  // Voltar fecha mesmo com texto; ao reabrir, o campo começa vazio.
  await dialogo.getByRole('button', { name: 'Voltar' }).click();
  await expect(dialogo).toBeHidden();
  dialogo = await abrirCancelar(page);
  await expect(dialogo.getByLabel('Motivo')).toHaveValue('');
  expect(mock.corposAcao).toEqual([]);
});

test('envio: carregando, sem duplo envio e nada fecha até a resposta', async ({ page }) => {
  const mock = await entrar(page, 'solicitante@exemplo.com', {
    sementes: [{ status: 'solicitada' }],
    atrasoMotivoMs: 1500,
  });
  const dialogo = await abrirCancelar(page);
  await dialogo.getByLabel('Motivo').fill('Viagem desmarcada.');
  await dialogo.getByRole('button', { name: 'Confirmar' }).dblclick();

  const enviando = dialogo.getByRole('button', { name: 'Cancelando...' });
  await expect(enviando).toBeVisible();
  await expect(enviando).toBeDisabled();
  await expect(dialogo.getByRole('button', { name: 'Voltar' })).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(dialogo).toBeVisible();

  await expect(dialogo).toBeHidden();
  await expect(page.locator(CARTAO).first().getByText('Cancelada', { exact: true })).toBeVisible();
  expect(mock.corposAcao).toEqual([{ acao: 'cancelar', corpo: { motivo: 'Viagem desmarcada.' } }]);
});

test('erro da API: o diálogo fica aberto com o texto e a mensagem; nova tentativa funciona', async ({
  page,
}) => {
  const mock = await entrar(page, 'solicitante@exemplo.com', {
    sementes: [{ status: 'solicitada' }],
    erroMotivo: {
      status: 400,
      codigo: 'motivo_obrigatorio',
      mensagem: 'Informe o motivo do cancelamento.',
      vezes: 1,
    },
  });
  const dialogo = await abrirCancelar(page);
  await dialogo.getByLabel('Motivo').fill('Primeira tentativa');
  await dialogo.getByRole('button', { name: 'Confirmar' }).click();

  await expect(dialogo.getByText('Informe o motivo do cancelamento.')).toBeVisible();
  await expect(dialogo).toBeVisible();
  await expect(dialogo.getByLabel('Motivo')).toHaveValue('Primeira tentativa');
  await expect(dialogo.getByRole('button', { name: 'Confirmar' })).toBeEnabled();

  await dialogo.getByRole('button', { name: 'Confirmar' }).click();
  await expect(dialogo).toBeHidden();
  expect(mock.corposAcao.map((c) => c.acao)).toEqual(['cancelar', 'cancelar']);
  expect(mock.reqs[0]?.status).toBe('cancelada');
});

test('motivo devolvido pela API aparece no cartão e no detalhe', async ({ page }) => {
  await entrar(page, 'autorizador@exemplo.com', {
    sementes: [{ status: 'negada', motivo: 'Veículo em manutenção.' }],
  });
  const cartao = page.locator(CARTAO).first();
  await expect(cartao.getByText('Motivo: Veículo em manutenção.')).toBeVisible();

  await cartao.getByRole('link').first().click();
  await expect(page.getByRole('region', { name: 'Resumo' })).toContainText(
    'Motivo: Veículo em manutenção.',
  );
});

test('sem motivo (null) nada é exibido', async ({ page }) => {
  await entrar(page, 'autorizador@exemplo.com', { sementes: [{ status: 'autorizada' }] });
  await expect(
    page
      .locator(CARTAO)
      .first()
      .getByText(/^Motivo:/),
  ).toHaveCount(0);
});
