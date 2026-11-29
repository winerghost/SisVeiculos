# Fase 0 — Revisão do recurso "Trajeto no mapa" (`trajeto_mapa`)

Data: 28/11/2026. Status: **recomendações aprovadas pelo dono (28/11/2026)**; D3 e D4 seguem em aberto. Fases 1 a 4 implementadas; falta a Fase 5.
Fontes: cinco revisões somente leitura (banco, backend, frontend/infra, segurança/LGPD e pesquisa do provedor).
Base: `docs/prompt-claude-code-mapa-trajeto.md` e `docs/plano-mapa-trajeto.md`.

## 1. Bloqueios e riscos altos

| # | Risco | Evidência | Efeito |
|---|---|---|---|
| R1 | Termos da HeiGIT (OpenRouteService) proíbem enviar dados pessoais e não há acordo de tratamento (DPA). A HeiGIT não decide se um dado é pessoal. | Fórum e FAQ oficiais, lidos por resumo/trecho; o texto integral dos termos **não foi lido** | Endereço digitado e ponto tocado podem ser dado pessoal. Precisa do encarregado antes de ligar |
| R2 | `api.openrouteservice.org` foi removido em 24/11/2026. Base atual: `https://api.heigit.org` (`/pelias/v1/...` e `/openrouteservice/v2/...`) | Anúncios no fórum oficial | O adaptador nasce no host novo; atualizar o link de planos no plano |
| R3 | Provedor fora do ar ou cota esgotada = ninguém solicita veículo (a especificação ignora o texto e exige a rota) | Prompt, linhas 30-34 | Função central parada por serviço sem SLA |
| R4 | O texto do mockup 84 ("As coordenadas ficam só no sistema") é falso: vão à HeiGIT, e o navegador envia IP e área vista ao OpenFreeMap | `plano-mapa-trajeto.md:39` | Corrigir antes da Fase 1 (`CATALOGO`) |
| R5 | Criação com dois INSERTs não é atômica: sobra requisição sem trajeto ocupando o veículo | `supabase_repo.py:682-684` | RPC transacional única |
| R6 | 1 worker e 8 threads: chamadas lentas ao provedor param a API | `backend/Dockerfile:28` | Prazo total curto (~5 s), semáforo, disjuntor, teto global de cota |
| R7 | O texto `trajeto` gerado leva endereço preciso, km e tempo a n8n (todos os eventos), BI/Looker, relatórios, exportação e imagem compartilhada, e **sobrevive ao expurgo** de 12 meses | `requisicoes.py:215-220`, migration `20261123143344:35` | Documentar na LGPD e decidir (D4) |
| R8 | `--build` antes do `db push` derruba a API (colunas de configuração listadas explicitamente) | `supabase_repo.py:73-79` | Nas Fases 1 e 3: migration primeiro |
| R9 | A limpeza pré-lançamento passa a recusar (LD004) quando a tabela nova existir | `supabase/ops/limpar_dados_de_teste.sql:255-265` | Script, testes e runbook mudam na Fase 3 |
| R10 | Nenhum e2e exercita o CSP (Playwright serve sem os cabeçalhos do nginx) | `playwright.config.ts:21` | O mapa pode passar no CI e quebrar em produção |
| R11 | O expurgo via `pg_cron` pode não estar agendado em produção (leitura antiga: 2 de 4 jobs; **não reconfirmado**) | `docs/analise-limpeza/A1-sql.md:142-144` | Afeta também `localizacoes_viagem`; conferir `cron.job` |

## 2. Decisões pendentes (com recomendação)

| # | Pergunta | Alternativas e trade-off | Recomendação |
|---|---|---|---|
| D1 | A AGU/encarregado aceita HeiGIT e OpenFreeMap no exterior? | Parecer negativo exige auto-hospedar (VPS pesada) | Desenvolver com a flag desligada; ligar em produção só com parecer |
| D2 | Provedor fora do ar com a flag ligada? | (a) bloquear: fiel à especificação, para o serviço; (b) texto livre só quando o **backend** constatar a falha: requisição sem mapa; (c) 2º provedor: outro parecer | (b) |
| D3 | Vigilante e motorista veem o mapa? | Pela regra "quem vê o texto", sim; vigilante hoje não vê observação nem motivo | Decisão do dono; se motorista vir, inclui `/motorista/detalhe` |
| D4 | Rótulo com endereço e número pode ir ao n8n, BI e imagem, e ficar sem prazo? | Limitar a local/bairro reduz exposição e precisão | Confirmar; limitar rótulo a ~150-200 caracteres e recusar rótulo com coordenadas |
| D5 | Rótulo forjável (texto diz um lugar, ponto é outro) | (a) texto livre limpo, como hoje: simples; (b) token HMAC por resultado: impede forja, muda o contrato e complica o toque no mapa; (c) reverso no servidor: gasta cota | (a) na v1, sem chamar o texto de "verificado" |
| D6 | Verbo dos endpoints | GET (especificação): coordenadas podem ir a logs do CloudPanel/Cloudflare; POST: nada na URL | POST nos três |
| D7 | Como entregar o mapa no detalhe? | Embutir no detalhe: risco de vazar em listas; endpoint próprio: 1 chamada a mais | `GET /api/requisicoes/<id>/trajeto-mapa` com ação `ver_trajeto_mapa` |
| D8 | Flag e tabela na exportação/importação? | Dentro: um arquivo importado liga recurso com decisão LGPD | Fora, como `compartilhar_imagem` |
| D9 | Flag desligada depois: mostrar mapa já gravado e enviá-lo no webhook? | | Esconder e omitir, sem apagar |
| D10 | Distância máxima e busca restrita? | | 500 km, `boundary.country=BR`, foco na sede |
| D11 | Titular da conta HeiGIT; pedir plano Collaborative? | A chave é pessoal (uma conta por pessoa) | Conta ligada a responsável institucional |
| D12 | Exceção do n8n no CLAUDE.md | A especificação pede registrar "só depois"; sem aprovação antes, a Fase 3 viola a regra permanente | Aprovar antes da Fase 3 |
| D13 | Selo "Novo" e caixa de aviso do mockup 84 | A API não tem esses campos | Sem selo; aviso dentro da descrição |

**D14 (pedido do dono em 29/11/2026, substitui a origem padrão do prompt): a origem vem automaticamente da posição
do celular.** Vale para a Fase 4: leitura única (sem rastreamento) ao escolher o trajeto, rótulo obtido por
`POST /api/mapa/reverter`, sempre editável. Permissão negada, sem sinal ou posição imprecisa: o usuário busca o
endereço (a sede, se configurada, é só reserva; `MAPA_SEDE_*` passa a ser opcional). A busca deve passar a usar a
posição como foco (ajuste no backend). LGPD: a posição da pessoa, que pode ser a residência, vai à HeiGIT e fica
na requisição; incluir no parecer (D1) e na decisão D4.

**Respostas do dono (29/11/2026):** D3: vigilante e motorista podem ver o mapa. D4: sim, com a origem gravada só
como rua e bairro, sem número, e com as coordenadas aproximadas (3 casas, cerca de 110 m) antes do cálculo da
rota. D12: exceção do n8n aprovada e registrada no `CLAUDE.md`.

**Fase 3 (29/11/2026).** Implementada, sem commit. A origem é gravada como rua, bairro e cidade. Antes de ligar a
flag: conferir em produção, após o `db push`, `select jobname, schedule, active from cron.job` (o job
`expurgar-trajetos` precisa estar ativo, ou o prazo de 12 meses não é cumprido) e `cron.job_run_details`; decidir se
o **destino** residencial também deve ser aproximado (hoje é exato, com o nome completo do local).

## 3. Plano ajustado por fase

**Antes da Fase 1:** D8 e o texto corrigido da flag; D1 pode correr em paralelo.

1. **Flag.** Migration `20261210120000_trajeto_mapa.sql` (cópia do molde, 22ª chave), fora da exportação; modelos, repositório, `CATALOGO`, validação; completar `CHAVES_RECURSOS` dos mocks (14 de 21 hoje). Deploy: `db push` **antes** do `--build`.
2. **Backend do mapa.** URL fixa em `api.heigit.org`, chave no cabeçalho (nunca na query; prefixo a confirmar), `trust_env=False`, sem redirect, resposta limitada; semáforo, disjuntor, limite por usuário e teto global; papéis iguais aos da criação; cache em memória com 5 casas decimais; `origem_padrao` e textos de distância/tempo vindos da API; recusar ligar a flag sem chave; `.env.example` **e** `docker-compose.yml` (variáveis não chegam sozinhas ao container).
3. **Persistência.** Três migrations: tabela (RLS, append-only, só `SELECT` para `service_role`, auditoria sem coordenadas), RPC que relê a flag e grava tudo, expurgo com cron próprio. `trajeto_mapa` entra em `CAMPOS_CRIACAO` (senão flag desligada dá 400). Webhook por allowlist com regressão. Limpeza pré-lançamento e runbook. Teste de concorrência pela RPC nova.
4. **Front.** Seletor como camada de tela cheia **fora do `<form>`** (rota própria perde o formulário); modo texto/mapa fixado na montagem; remover `trajeto` do ditado por voz; botões de zoom próprios (≥ 44 px); fluxo por busca + lista sem WebGL2. MapLibre v6 (só ESM, WebGL2; build CSP não existe mais), versão exata e madura, `setWorkerUrl` local sem `blob:`; CSP só com `https://tiles.openfreemap.org` em `connect-src` (confirmar por captura de rede); conferir MIME se o worker sair como `.mjs`. Atribuição completa: OpenFreeMap, © OpenMapTiles, OpenStreetMap e openrouteservice by HeiGIT. Teste de CSP com a imagem nginx real.
5. **Endurecimento.** `revisor-seguranca`, `caplog` sem coordenadas, auditorias, docs LGPD e logs, mockups recapturados.

Mockups x telas atuais: manter o botão "Enviar requisição", o fundo branco, os campos e a linha do tempo atuais. Faltam desenhos para busca vazia, erro, carregando, sem WebGL, escolha da origem e detalhe antigo sem mapa.

## 4. Não confirmado

Texto integral de termos, planos e retenção da HeiGIT (abrir `https://account.heigit.org/info/tos`, `/plans` e `/transparency-statement`); permissão para armazenar rota e licença dos resultados (CC-BY ou CC-BY-SA); prefixo do `Authorization`; qualidade da busca em Palmas; logs do CloudPanel e Cloudflare; estado real do banco e do `cron.job`; peso do MapLibre e extensão do worker no build; baseline de lint e testes.

## 5. Deploy

Fase 0: nada a publicar, sem `--build` e sem migration.
