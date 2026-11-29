# Prompt para o Claude Code — Acompanhamento, Comunicação e Avaliação

Cole o texto abaixo no Claude Code, aberto na raiz do projeto SisVeiculos.
Confira a seção "Decisões" antes de colar e corrija o que não for o que você quer.
Pré-requisito ideal: o `trajeto_mapa` (prompt `docs/prompt-claude-code-mapa-trajeto.md`) com as Fases 1 a 4 concluídas.

---

Implemente quatro recursos opcionais no SisVeiculos, cada um com flag própria em Configurações, em fases, parando ao fim de cada uma para eu aprovar:
`chegada_prevista`, `avaliacao_viagem`, `comunicacao_requisicao` e `acompanhamento_ao_vivo`.

## Leia antes de escrever qualquer código
1. `CLAUDE.md` (regras inegociáveis: o backend manda, LGPD, RLS, deploy, "Como trabalhar").
2. `docs/plano-mapa-trajeto.md` e `docs/prompt-claude-code-mapa-trajeto.md` (o mapa é a base de `chegada_prevista` e `acompanhamento_ao_vivo`).
3. `docs/lgpd-localizacao.md`, `docs/plano-motorista-vigilante.md` e `docs/plano-web-push.md`.
4. Molde de flag: `supabase/migrations/20261205120000_compartilhar_imagem.sql` e tudo que ela toca (`modelos.py`, `supabase_repo.py`, `admin_configuracoes.py`, `validacao_admin.py`, `privado.dados_colunas`, `frontend/e2e/recursos.ts`).
5. Como o projeto já faz atualização de tela, notificações e localização do motorista: `frontend/src/components/faixa-atualizacao.tsx`, `frontend/e2e/tempo-real.spec.ts`, `services/notificacoes.py`, `services/localizacao.py`, `frontend/src/components/localizacao-registro.tsx` e os mockups `65` e `66`. Reaproveite esses padrões em vez de criar outros.

## Aprovação
A AGU aprovou os quatro recursos. NÃO invente número de processo nem referência de aprovação: pergunte-me qual referência registrar em `docs/lgpd-localizacao.md`.

## Decisões (padrão; pergunte-me antes da Fase 0 se alguma estiver em aberto)
- Todos desligados por padrão e habilitados só pelo admin. Desligar nunca apaga dados. `chegada_prevista` e `acompanhamento_ao_vivo` dependem de `trajeto_mapa`; `avaliacao_viagem` e `comunicacao_requisicao` não têm dependência.
- Mensagens e telas em pt-BR, no visual do projeto. Não há mockups destas telas: na Fase 0 proponha os layouts em `docs/mockups/` (peça-me para gerá-los no Claude) e só crie telas depois que eu aprovar.

### `chegada_prevista`
- A API calcula na leitura (não grava coluna): `chegada_prevista_em` = saída real + duração estimada da rota. Enquanto a requisição está autorizada e sem saída real, usa a saída prevista. Devolve também `situacao_chegada` (`no_prazo` ou `atrasada`), como `situacao_horario` faz hoje. O front só exibe.
- É informativa: não reserva nem bloqueia o veículo e não muda a regra "uma requisição aberta por veículo".

### `avaliacao_viagem`
- Só o solicitante da requisição concluída avalia, uma única vez (único por requisição): nota de 1 a 5 e comentário opcional (até 300 caracteres, mesma limpeza de texto das demais). A avaliação é da viagem e do veículo, nunca de uma pessoa: o texto da tela orienta a não citar nomes.
- Prazo para avaliar: 7 dias após a conclusão (confirme comigo). Append-only, com auditoria.
- Autorizador e admin veem nota e comentário na requisição. O motorista não vê. Os dashboards mostram só dados agregados (média por período e por veículo). O comentário nunca vai para IA, relatórios, calendário, push nem logs.

### `comunicacao_requisicao`
- Mensagens de texto (até 500 caracteres, sem anexos) dentro da requisição, entre solicitante, autorizadores, motorista designado e admin. Só enquanto a requisição está aberta (solicitada, autorizada ou em uso); depois fica só leitura.
- Sem editar nem apagar (append-only). O admin pode ocultar uma mensagem (ocultar, não apagar), com auditoria, porque texto livre pode conter dado pessoal.
- Cada mensagem gera notificação no sino e push genérico ("Nova mensagem na requisição"), sem nenhum trecho do texto. Novos tipos entram nos mapas fixos de `services/notificacoes.py`. Rate limit por usuário. A tela se atualiza pelo mecanismo que o projeto já usa.

### `acompanhamento_ao_vivo`
- Posição do veículo enquanto a requisição está `em_uso`. Quem envia: o motorista designado, quando o recurso Motorista está ligado; sem motorista, o solicitante. Confirme comigo.
- Limite técnico a explicar na tela de aviso: o PWA só envia a posição com o app aberto em primeiro plano (use Geolocation `watchPosition` + Wake Lock quando houver). Com a tela bloqueada o envio pode parar.
- Consentimento pedido UMA vez, sem perguntar a cada viagem: na primeira vez em que o usuário for enviar a posição, mostre a tela de aviso (padrão do mockup 65) e grave o aceite no backend, na tabela `consentimentos_localizacao` (usuário, versão do termo, data; append-only, RLS deny-by-default). Com aceite vigente, o envio começa sozinho ao registrar a saída, sem nova tela. A API recusa posição de quem não tem aceite vigente.
- Transparência permanente: enquanto envia, mostre um indicador fixo "Compartilhando localização" com botão "Parar". O usuário pode revogar o aceite quando quiser (em Segurança ou no perfil): revogar para o envio e a próxima viagem volta a pedir. Se o texto do termo mudar (nova versão), pede de novo.
- Permissão do navegador: não peça de novo se já foi concedida. Consulte `navigator.permissions.query({ name: 'geolocation' })` e só chame a geolocalização com estado `granted` ou `prompt`; com `denied`, mostre as instruções (padrão do mockup 66). Em alguns aparelhos o sistema operacional pode voltar a perguntar, e isso o app não controla: explique na tela.
- O mesmo aceite vale para a localização do registro de saída e chegada do motorista (flag `motorista_localizacao`), sem perguntar a cada registro. Isso muda o fluxo atual: apresente o impacto e espere minha confirmação antes de alterar.
- Base legal: o registro guarda o aceite, mas a base legal vem da AGU (consentimento pode não ser a base adequada no contexto de trabalho). Pergunte-me o que a AGU definiu antes de redigir o texto do termo.
- Envio no máximo a cada 20 s, com `latitude`, `longitude` e `precisao_m` validados por `validar_localizacao`. O envio para quando a chegada é registrada ou a requisição sai de `em_uso`. A API recusa posição de quem não é o remetente autorizado (anti-IDOR) e com o recurso desligado.
- Tabela `posicoes_viagem` (append-only, RLS deny-by-default, só o backend lê). Retenção: 30 dias após a conclusão, com expurgo agendado como em `localizacoes_viagem` (confirme o prazo comigo).
- Quem vê: autorizador e admin, no detalhe da requisição em uso, no mapa do mockup 83: último ponto, "atualizado há X s" e estado "sem sinal" após 2 minutos. Atualização por polling a cada 15 s via Flask (não use Supabase Realtime: ele exigiria abrir o RLS). Auditar a abertura do acompanhamento (no máximo uma linha a cada 10 min por usuário e requisição), nunca as coordenadas.
- Fora desta entrega: trilha histórica, recálculo de ETA e geofencing.

## Regras gerais
- Backend manda: toda regra e validação no Flask e no banco; o front só exibe o que a API informa (`acoes_permitidas`, `eu.recursos`). Mensagens de erro fixas, sem ecoar coordenadas nem texto digitado.
- Webhook n8n (REGRA PERMANENTE): posições e mensagens NUNCA vão para o n8n. Para `avaliacao_viagem` proponha um evento mínimo com a nota (sem comentário) e espere minha aprovação antes de implementar; registre a exceção no CLAUDE.md só depois.
- Banco: migrations novas com timestamp maior que a última existente (confira com `ls supabase/migrations`); nunca edite migrations antigas; RLS em tudo; migrations só pelo pipeline.
- LGPD: atualize `docs/lgpd-localizacao.md` (posições, retenção, quem vê, auditoria) e crie um doc curto por recurso.

## Fases (uma por vez; ao fim de cada: ruff, black, pytest, eslint, tsc, prettier e e2e relevantes, resumo, aviso se precisa de `--build`, e PARE esperando meu OK)
0. Revisão: leia tudo, liste dúvidas, conflitos com o CLAUDE.md e riscos; escreva `docs/plano-acompanhamento-comunicacao-avaliacao.md` com as decisões e proponha os layouts. Não escreva código.
1. `chegada_prevista`: flag, cálculo na API, exibição, testes.
2. `avaliacao_viagem`: flag, tabela, endpoints, tela, agregados nos dashboards, testes (inclui concorrência: duas avaliações simultâneas, só uma persiste).
3. `comunicacao_requisicao`: flag, tabela, endpoints, notificações, tela, testes de permissão e IDOR.
4. `acompanhamento_ao_vivo`: flag, tabelas (`posicoes_viagem` e `consentimentos_localizacao`) e expurgo, envio, visualização, tela de aviso única, indicador "Compartilhando localização", testes (incluindo remetente indevido, recurso desligado, sem aceite, aceite revogado e nova versão do termo) e e2e com geolocalização simulada.
5. Endurecimento: `revisor-seguranca`, `pip-audit`, `npm audit`, LGPD, README dos mockups e, no CLAUDE.md, só linhas curtas e necessárias.

## Como trabalhar
- Apresente alternativas com trade-offs antes de decisões não triviais e aguarde minha confirmação.
- Mudanças pequenas e testadas. Nunca desabilite RLS nem validações para "fazer funcionar".
- Nunca leia, imprima nem commite o `.env` ou segredos.
- Não faça commit nem push, e não mexa na VPS; só quando eu pedir.
- Ao fim de cada fase diga explicitamente se o servidor precisa de `docker compose up -d --build`, decidindo por `git diff --name-only`.
- Em dúvida sobre produto ou LGPD, pergunte em vez de presumir.
