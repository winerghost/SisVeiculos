# Troca para Google Maps

Data: 29/11/2026. Status: **decidido pelo dono: caminho C** (seção 4.1): mapa atual mais o link "Abrir no Google Maps". As opções 2a e
2b não serão feitas agora; o texto abaixo fica como registro.
Pedido: "utilize mapas do google"; o dono escolheu a troca completa (opção 2).

## 1. O que as páginas oficiais dizem

Lidas por inteiro: políticas de
[Routes](https://developers.google.com/maps/documentation/routes/policies),
[Places](https://developers.google.com/maps/documentation/places/web-service/policies) e
[Geocoding](https://developers.google.com/maps/documentation/geocoding/policies).

| Dado | Pode guardar? |
|---|---|
| `place_id` | Sim, sem prazo |
| Latitude e longitude | Até 30 dias corridos; depois apagar |
| Desenho da rota, duração, distância, endereço | Só se os termos específicos permitirem; as políticas não dão exceção |

As mesmas páginas proíbem criar conteúdo derivado do conteúdo do Google e exigem atribuição visível.

**Não lido:** os [termos específicos](https://cloud.google.com/maps-platform/terms/maps-service-terms) (a página não
entrega o texto à ferramenta). Alguém precisa lê-los antes de ligar o recurso.

## 2. Conflito com o sistema atual

| Hoje | Com a troca completa (pela regra geral acima) |
|---|---|
| Coordenadas, rota, distância e duração por 12 meses (`requisicoes_trajetos`, só inserção) | Coordenadas até 30 dias; rota, distância e duração não são gravadas |
| Texto `trajeto` (obrigatório) gerado dos rótulos do provedor | Voltaria a ser o texto digitado |
| Rótulo da origem (rua, bairro, cidade) vindo do provedor | Não gravar |
| Chegada prevista usa a duração gravada | Recalcular ao vivo (custo e dúvida sobre conteúdo derivado) ou suspender |
| n8n recebe rótulos, distância e duração | Deixa de receber |

## 3. Alternativas

| | 2a. Mapa do Google, dados atuais | 2b. Tudo do Google |
|---|---|---|
| Mapa na tela | Google | Google |
| Busca, endereço e rota | OpenRouteService (sem mudança) | Google |
| Gravação, chegada prevista, n8n | Sem mudança | Mudam conforme a seção 2 |
| Busca de endereços | Igual à de hoje | Tende a melhorar (não testado) |
| Chaves | 1, no navegador | 2: navegador e servidor |
| Banco | Nenhuma migration | Novas migrations e expurgo diário |
| Tamanho | Médio (front, CSP, testes) | Grande (banco, backend, front, LGPD) |

**Recomendação: 2a.** Entrega o mapa do Google sem desfazer a Fase 3 do mapa nem a Fase 1 da chegada prevista.
Se a busca não encontrar bem os endereços de Palmas num teste real, reavaliar o 2b.

A confirmar nos termos para o 2a: exibir rota e pontos do OpenRouteService (base OpenStreetMap, com atribuição)
sobre o mapa do Google.

## 4. Fases do 2a

0. **Dono:** projeto no Google Cloud com faturamento; chave restrita ao domínio e só à Maps JavaScript API; teto de
   cota e alerta de gasto; leitura dos termos; parecer da AGU (o navegador passa a enviar IP e área vista ao Google);
   aprovar a exceção ao `CLAUDE.md` (hoje o front só leva URL e `anon key`).
1. **Front e CSP:** trocar `components/mapa/mapa-base.tsx` e o que depende dele; remover MapLibre
   (`maplibre-gl`, `scripts/copiar-maplibre.mjs`); abrir no CSP só os domínios exigidos pela documentação do Google
   (a lista, e se exige `unsafe-eval`, a confirmar; se exigir, volto a perguntar antes). Busca e lista continuam
   funcionando se o mapa não carregar.
2. **Verificação:** e2e com o Google simulado, teste na imagem nginx sem violação de CSP, teste em celular real.
3. **Documentos:** `CLAUDE.md`, `trajeto-mapa.md`, LGPD, `.env.example`, deploy. A chave do navegador entra no
   build (`--build`).

Rollback: reverter o commit e refazer o `--build`; nenhum dado muda.

### 4.1 CSP (dono escolheu o 2a; fase 1 parada nesta decisão)

Os [dois exemplos oficiais](https://developers.google.com/maps/documentation/javascript/content-security-policy)
trazem `'unsafe-eval'` e `blob:`. A versão estrita exige nonce por requisição, que o export estático não tem. Não
testado: se o mapa funciona sem `'unsafe-eval'`.

| Caminho | Efeito |
|---|---|
| A. Mapa isolado em `iframe` (recomendado) | Página própria com CSP afrouxado, `sandbox` sem `allow-same-origin`; o app mantém o CSP e o Google não alcança a sessão. Mais código; compatibilidade do Maps e da restrição de chave com o `sandbox` só se confirma com chave real |
| B. Afrouxar o CSP do app inteiro | Mais simples; scripts do Google e `'unsafe-eval'` rodam junto do token de login |
| C. Manter o mapa atual e só um botão "Abrir no Google Maps" | Sem chave, custo nem mudança de CSP; o mapa na tela não muda |

## 5. Se for o 2b

Antes de qualquer código: leitura dos termos específicos, decisão sobre cada linha da seção 2, o que fazer com os
trajetos já gravados do OpenRouteService e novo parecer da AGU. O plano de fases só é fechado depois disso.

## 6. Custo

Há [cota grátis mensal por serviço](https://developers.google.com/maps/billing-and-pricing/overview), com conta de
faturamento. Valores e cotas a conferir na conta no dia da ativação.
