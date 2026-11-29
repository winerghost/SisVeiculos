# Plano de ação — Mapa para traçar o trajeto (recurso opcional `trajeto_mapa`)

Status: HISTÓRICO. Proposta original, já implementada com mudanças; vale `docs/trajeto-mapa.md` e `docs/fase0-mapa-trajeto.md`.
Padrão do projeto: recurso opcional, desligado por padrão, habilitado pelo admin em Configurações;
o backend é a fonte da verdade (CLAUDE.md, "Recursos opcionais").

## 1. Objetivo
Ao solicitar um veículo, o usuário escolhe origem e destino num mapa (como no Uber), vê a rota,
a distância e o tempo estimado, e esses dados vão direto para a requisição, sem digitar o trajeto.
Desligado em Configurações, tudo segue como hoje (campo de texto).

## 2. O que o projeto já tem (achados da análise)
- `trajeto` é texto livre, obrigatório, até 500 caracteres (`services/validacao.py`). Ele alimenta:
  busca (`ilike`), relatórios (`incluir_trajeto`), bloco `resumo` do webhook n8n, detalhe e cartões.
  Regra de ouro: gerar o texto `trajeto` no backend a partir da rota mantém tudo isso funcionando.
- Padrão de flag já maduro: coluna em `configuracoes` + `configuracoes_validar` + auditoria +
  `privado.dados_colunas` (export/import) + `modelos.Configuracoes` + `supabase_repo` + `CATALOGO`
  (`admin_configuracoes.py`) + `validacao_admin` + mocks do front. Molde: migration
  `20261205120000_compartilhar_imagem.sql`.
- CSP restritivo (`frontend/security-headers.conf`): `img-src` e `connect-src` só `'self'` e Supabase;
  `worker-src 'self'`. Mapa com tiles externos exige editar o CSP (conta como `frontend/` => `--build`).
  Hoje a localização do motorista abre link externo "Abrir no mapa" justamente por causa do CSP.
- Já existem: `localizacoes_viagem` (coordenadas só para admin, retenção 12 meses, base legal ainda
  pendente com a AGU, ver `docs/lgpd-localizacao.md`), `geolocation=(self)` liberado, `httpx` no
  backend, `flask-limiter` (memória) e o hábito de testes `pytest` + Playwright com mocks.
- CLAUDE.md lista GPS como fora do escopo da v1 e exige consultar `docs/mockups/` antes de criar tela
  (não há mockup de mapa: criar um antes da tela).
- REGRA PERMANENTE do webhook: dado novo ligado à requisição deve chegar ao n8n em saída e chegada
  (tabela nova exige `_detalhes_webhook` + teste de regressão).

## 3. Decisões com trade-offs

### 3.1 Provedor de mapa, busca de endereço e rota
| | A. Google Maps Platform | B. Stack OpenStreetMap em serviços gratuitos (recomendada p/ começar) | C. OSM auto-hospedado na VPS |
|---|---|---|---|
| Qualidade da busca (POIs, endereços BR) | Melhor | Boa, a validar em Palmas-TO | Igual à B (mesmos dados) |
| Custo | Cotas gratuitas por SKU (ex.: 10 mil rotas e 10 mil geocodificações/mês); acima, ~US$ 5 por mil rotas | R$ 0 | R$ 0 de API, mas CPU/RAM/disco da VPS |
| Cadastro | Conta de faturamento (cartão) | Chave gratuita do OpenRouteService; plano colaborativo para órgão governamental (10 mil rotas/dia) | Nenhum |
| Privacidade/LGPD | Scripts e tiles do Google no navegador (IP e área vista vão ao Google) | Se tudo passar pelo backend, o provedor só vê consultas e coordenadas, sem usuário nem IP do servidor; tiles ainda saem do navegador | Nada sai da AGU |
| Operação | Simples | Simples; serviços gratuitos "como estão", sujeitos a mudança | Pesada: build do grafo, atualizações, RAM (Brasil inteiro pede ~12 GB; recortar por região reduz) |
| CSP | Libera vários domínios Google (scripts) | 1 domínio de tiles em `img-src`/`connect-src` | Só `'self'` |
Observação: para 1 veículo o volume é minúsculo; o custo não decide, o que decide é LGPD e operação.
Ressalvas a conferir antes de fechar: termos do Google sobre guardar resultados; política do Nominatim
público (máx. 1 req/s, pensado para uso leve) e dos tiles do OSM (não usar o servidor oficial em produção).
Decisão de arquitetura (vale para qualquer opção): interface `ProvedorMapa` no backend (buscar, reverter,
rota). Trocar de A/B/C vira configuração, sem refazer tela.

### 3.2 Biblioteca de mapa no front
- Leaflet (raster): leve, sem WebGL nem workers, CSP quase intocado; visual mais simples.
- MapLibre GL (vetorial): zoom suave, estilos, licença BSD, sem custo por carga; mais pesado, exige WebGL
  e `worker-src blob:` no CSP. Recomendação: MapLibre se o visual "tipo Uber" importa; Leaflet se priorizar
  CSP e peso do PWA.

### 3.3 Busca com autocomplete ou botão "Buscar"
- Autocomplete: melhor UX, mas multiplica chamadas (debounce 400 ms, mínimo 3 letras, cache e limite por usuário).
- Botão "Buscar" + tocar no mapa para marcar: muito menos chamadas e cabe nos limites gratuitos. Recomendo
  começar assim e subir para autocomplete se houver cota.

### 3.4 Origem da rota
(a) sempre a sede da AGU (endereço fixo configurável); (b) GPS do aparelho (pede permissão, impreciso em
ambiente fechado); (c) campo editável com a sede como padrão. Recomendo (c).

### 3.5 Onde guardar e quem vê
Nova tabela 1:1 `requisicoes_trajetos` (origem/destino com rótulo e coordenadas, distância em m, duração em s,
geometria codificada, provedor), append-only, RLS deny-by-default, só o backend lê.
Quem vê o mapa: apenas quem já vê o texto do trajeto. Fora por padrão: calendário, imagem compartilhada,
IA, relatórios e webhook levam só texto, distância e duração, nunca a geometria nem coordenadas
(a confirmar no item 6).
Retenção: alinhar com a política de localizações (12 meses) até a AGU decidir.

## 4. Arquitetura proposta
- Flag `trajeto_mapa` (sem dependências). Desligada, a API recusa os endpoints e ignora os campos novos.
- Endpoints (JWT, rate limit por usuário, resposta com `acoes_permitidas`):
  `GET /api/mapa/buscar?q=`, `GET /api/mapa/reverter?lat&lon`, `POST /api/mapa/rota` (preview).
- Criação da requisição com a flag ligada: o cliente manda só origem e destino (rótulo, lat, lon); o backend
  recalcula a rota (com cache curto de ~10 min por par de coordenadas arredondadas, evitando gasto duplo),
  valida limites (coordenadas, distância máxima, tamanho do rótulo), grava e gera `trajeto` =
  "Origem → Destino (X km, ~Y min)". O cliente nunca envia distância nem rota: não dá para forjar.
- Front: componente `SeletorTrajeto` na tela Nova requisição (campo de texto some com a flag ligada), mapa no
  detalhe da requisição, indicação de atribuição obrigatória (© OpenStreetMap contributors etc.).
- Chaves só no backend (`MAPA_PROVEDOR`, `ORS_API_KEY` em `.env`/`.env.example`); nada em log e nada de dados
  do usuário ou id de requisição enviados ao provedor.

## 5. Fases (cada uma implementada e testada antes da próxima)
0. Decisões (seção 6) + mockup da tela `docs/mockups/` + parecer da AGU sobre transferência internacional de dados.
1. Fundação da flag: migration `trajeto_mapa` (molde compartilhar_imagem), modelos, repo, CATALOGO, validação,
   mocks do front, testes de contrato. Sem tela ainda.
2. Backend do mapa: `ProvedorMapa` + adaptador do provedor escolhido, endpoints buscar/reverter/rota, cache,
   rate limit, erros fixos sem eco de coordenadas, testes com provedor falso (sem rede nos testes).
3. Persistência: migration `requisicoes_trajetos`, criação de requisição com a flag, geração do `trajeto`,
   `_detalhes_webhook` + teste de regressão do webhook, auditoria.
4. Front: `SeletorTrajeto`, detalhe com mapa, CSP ajustado, e2e Playwright com mapa simulado.
5. Endurecimento: revisão de segurança (agente revisor), pip-audit/npm audit, LGPD, doc de deploy.
Bônus futuro: comparar distância prevista com o km real (já existe `km_percorrido`) para apontar divergências.

## 6. Decisões que preciso de você
1. Provedor: A (Google), B (OSM em serviços gratuitos) ou C (auto-hospedado)? Recomendo B com `ProvedorMapa`.
2. Biblioteca: MapLibre ou Leaflet?
3. Busca: botão "Buscar" primeiro ou autocomplete desde já?
4. Origem: sede fixa, GPS ou campo editável com a sede como padrão?
5. Pode a AGU aceitar consultas de destino indo a serviço externo no exterior (LGPD, transferência internacional)?
   Se não, só a opção C serve. Quem consulto na AGU (encarregado/DPO)?
6. Coordenadas e rota ficam só no sistema, e o n8n recebe apenas texto, distância e duração. Confirma?
7. A VPS tem folga de RAM/disco para a opção C? (não sei a configuração)

## 7. Deploy quando implementado
Mudam `backend/` e `frontend/` (incluindo `security-headers.conf`): `docker compose up -d --build`.
Migrations pelo pipeline (`supabase db push`), nunca pelo servidor. Novas variáveis no `.env` da VPS.

## 8. Fontes consultadas (nov/2026)
- Google Maps Platform, preços: https://developers.google.com/maps/billing-and-pricing/pricing
- OpenRouteService, planos e limites: https://openrouteservice.org/plans/
- Política de uso do Nominatim: https://operations.osmfoundation.org/policies/nominatim/
- OpenFreeMap (tiles sem chave): https://openfreemap.org/quick_start/
