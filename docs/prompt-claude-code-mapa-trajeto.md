# Prompt para o Claude Code — Trajeto no mapa (`trajeto_mapa`)

Cole o texto abaixo no Claude Code, aberto na raiz do projeto SisVeiculos.
Antes de colar, confira a seção "Decisões" e corrija o que não for o que você quer.

---

Implemente o recurso opcional "Trajeto no mapa" (flag `trajeto_mapa`) no SisVeiculos, em fases, parando ao fim de cada uma para eu aprovar.

## Leia antes de escrever qualquer código
1. `CLAUDE.md`: regras inegociáveis (o backend manda, LGPD, RLS, deploy, "Como trabalhar").
2. `docs/plano-mapa-trajeto.md`: análise, arquitetura e fases já definidas.
3. Mockups: `docs/mockups/81-mapa-nova-requisicao.png`, `82-mapa-escolher-destino.png`, `83-mapa-detalhe-requisicao.png`, `84-configuracoes-trajeto-mapa.png`. Use também `03`, `10` e `12` como base de layout. Em conflito com o CLAUDE.md, vale o CLAUDE.md.
4. Molde de flag: `supabase/migrations/20261205120000_compartilhar_imagem.sql` e tudo que ela toca (`modelos.py`, `supabase_repo.py`, `admin_configuracoes.py`, `validacao_admin.py`, `privado.dados_colunas`, `frontend/e2e/recursos.ts`). Siga o mesmo caminho completo.
5. `docs/lgpd-localizacao.md` e `frontend/security-headers.conf`.

## O que o recurso faz
Com a flag ligada pelo admin em Configurações, o solicitante escolhe origem e destino num mapa, vê rota, distância e tempo estimados, e o trajeto vai direto para a requisição sem digitar. Desligada, tudo segue como hoje (campo de texto). Desligar nunca apaga dados já gravados.

## Decisões (padrão do plano; pergunte-me antes da Fase 0 se alguma estiver em aberto)
- Provedor: OpenRouteService (busca de endereço e rota), chamado SOMENTE pelo backend, atrás de uma interface `ProvedorMapa` que permita trocar de provedor por configuração.
- Tiles e biblioteca: MapLibre GL com tiles do OpenFreeMap, carregado sob demanda (import dinâmico) para não pesar o PWA.
- Busca: botão "Buscar" + tocar no mapa para ajustar. Sem autocomplete nesta versão.
- Origem: campo editável, com a sede da AGU como padrão, configurável por variáveis de ambiente (`MAPA_SEDE_ROTULO`, `MAPA_SEDE_LAT`, `MAPA_SEDE_LON`).
- Visibilidade: o mapa só aparece para quem já vê o texto do trajeto. Fora do mapa (calendário, imagem compartilhada, IA, relatórios, notificações, push e logs) nunca vão coordenadas nem geometria.
- n8n: segue a REGRA PERMANENTE do CLAUDE.md, mas só com rótulos de origem e destino, distância, duração e provedor. NUNCA coordenadas nem geometria. Isso é uma exceção nova: registre-a no CLAUDE.md só depois que eu aprovar.
- Retenção: igual à de `localizacoes_viagem` (12 meses), até a AGU decidir.

## Regras de comportamento (backend manda)
- Flag ligada: o cliente envia só `trajeto_mapa: {origem, destino}` (cada um com `rotulo`, `latitude`, `longitude`). O backend recalcula a rota (cache curto, ~10 min, por coordenadas arredondadas), valida tudo, grava e gera `trajeto` = "Origem → Destino (X km, ~Y min)". O cliente nunca envia distância, duração nem rota. O `trajeto` de texto vindo do cliente é ignorado.
- Flag desligada: `trajeto_mapa` é ignorado e os endpoints do mapa recusam com mensagem fixa. `trajeto` de texto continua obrigatório.
- Endpoints (JWT, rate limit por usuário, erros no formato `{"erro": {"codigo", "mensagem"}}`): `GET /api/mapa/buscar?q=`, `GET /api/mapa/reverter?lat&lon`, `POST /api/mapa/rota`.
- Validações: faixa de lat/lon, rótulo com tamanho máximo, distância máxima da rota, número de resultados. Mensagens de erro fixas, sem ecoar coordenadas ou texto digitado.
- Provedor: chave só no backend (`.env` e `.env.example`), `httpx` com timeout curto e sem seguir redirect, nunca enviar nome do usuário, id da requisição nem IP do cliente, nunca logar consultas nem coordenadas. Se o provedor falhar, devolver erro claro (503) sem derrubar o resto do sistema.
- Banco: tabela 1:1 `requisicoes_trajetos` (rótulos, coordenadas, `distancia_m`, `duracao_s`, geometria codificada, provedor, carimbo do servidor), append-only, RLS deny-by-default, só o backend lê, auditoria na criação e expurgo mensal como em `localizacoes_viagem`. Migrations novas com timestamp maior que `20261209120000`; nunca edite migrations antigas.

## Fases (uma por vez; ao fim de cada: ruff, black, pytest, eslint, tsc, prettier e e2e relevantes, resumo, aviso se precisa de `--build`, e PARE esperando meu OK)
0. Revisão: leia tudo acima, liste dúvidas e riscos que encontrar e proponha ajustes ao plano. Não escreva código.
1. Fundação da flag `trajeto_mapa` (sem dependências): migration, modelos, repositório, `CATALOGO` com o texto do mockup 84, validação, mocks do front, testes de contrato. Sem tela.
2. Backend do mapa: `ProvedorMapa` + adaptador do OpenRouteService, os três endpoints, cache, rate limit, testes com provedor falso (sem rede nos testes).
3. Persistência: migration `requisicoes_trajetos`, criação de requisição com a flag, geração do `trajeto`, `_detalhes_webhook` com teste de regressão, auditoria, expurgo.
4. Front: componente `SeletorTrajeto` e tela de destino conforme os mockups 81 e 82, mapa no detalhe (mockup 83), flag lida de `eu.recursos`. Ajuste do CSP em `frontend/security-headers.conf` (apenas os hosts de tiles, estilo, glifos e sprite do OpenFreeMap em `img-src`/`connect-src`, e `worker-src blob:` se o MapLibre exigir; confirme quais antes). Service worker: não cachear tiles de forma persistente. Atribuição "© OpenStreetMap contributors" sempre visível. Alvos de toque ≥ 44 px, teclado, `prefers-reduced-motion`, e fluxo utilizável sem o mapa (busca + lista). e2e Playwright com mapa simulado, sem baixar tiles reais.
5. Endurecimento: revisão com o agente `revisor-seguranca`, `pip-audit`, `npm audit`, LGPD (`docs/lgpd-localizacao.md` e um doc curto do recurso), README dos mockups, e no CLAUDE.md só linhas curtas e necessárias.

## Como trabalhar
- Apresente alternativas com trade-offs antes de decisões não triviais e aguarde minha confirmação.
- Mudanças pequenas e testadas. Nunca desabilite RLS nem validações para "fazer funcionar".
- Nunca leia, imprima nem commite o `.env` ou segredos.
- Não faça commit nem push, e não mexa na VPS; só quando eu pedir.
- Ao fim de cada fase diga explicitamente se o servidor precisa de `docker compose up -d --build`, decidindo por `git diff --name-only`. Migrations só pelo pipeline (`supabase db push`).
- Em dúvida sobre produto, LGPD ou provedor, pergunte em vez de presumir.
