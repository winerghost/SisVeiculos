# Fase 0 — Chegada prevista, Avaliação, Comunicação e Acompanhamento ao vivo

Data: 28/11/2026. Status: **revisão concluída, aguardando o dono**. Nenhum código destes recursos foi escrito.
Base: `docs/prompt-claude-code-acompanhamento-comunicacao-avaliacao.md` e quatro revisões somente leitura
(banco, backend, frontend, segurança/LGPD). Nada foi executado contra o banco.
Layouts e pedidos de mockup: `docs/mockups/propostas-85-97.md`.

## 1. Decisões do dono (28/11/2026)

| # | Tema | Decisão |
|---|---|---|
| 1 | Aprovação da AGU | Aprovado. Sem número de referência informado (não inventar) |
| 2 | Prazo para avaliar | 7 dias após a conclusão |
| 3 | Quem envia a posição | Só o motorista designado. Difere do prompt, que previa o solicitante sem motorista |
| 4 | Retenção das posições | 30 dias (ver pergunta P4 sobre a data de início) |
| 6 | Ordem | Revisão agora, concluir o mapa (Fases 2 a 4) e só depois implementar |

Consequências da decisão 3: `acompanhamento_ao_vivo` depende de `trajeto_mapa` **e** `motorista`; viagem sem
motorista designado fica sem posição; saída registrada por outra pessoa só inicia o envio quando o motorista
abrir o app; o remetente precisa ser conferido a cada posição (o motorista pode ser trocado em uso).

## 2. Corrigir antes (problema que já existe hoje)

O texto ao motorista diz que a localização é "visível apenas ao administrador"
(`frontend/src/components/cartao-requisicao.tsx:173`, `admin_configuracoes.py:71-72`). As coordenadas de saída e
chegada também vão ao n8n (exceção do webhook) e entram na exportação JSON, cópias que o expurgo de 12 meses não
alcança. `docs/lgpd-localizacao.md` omite as duas. Recomendo corrigir textos e documento já, e definir a retenção
no n8n.

## 3. Riscos altos

| # | Recurso | Risco |
|---|---|---|
| R1 | chegada | A rota é só de ida; "chegada" no sistema é a volta que libera o veículo. Quase toda viagem apareceria "atrasada" |
| R2 | chegada | A duração só existe após a Fase 3 do mapa; requisição sem rota fica sem previsão |
| R3 | ao vivo | Aceite único com `motorista_localizacao`: hoje sem coordenada não se registra saída nem chegada, então recusar ou revogar impediria o trabalho |
| R4 | ao vivo | "Consentimento" provavelmente não é a base legal adequada (subordinação). Depende da AGU |
| R5 | ao vivo | O PWA para de enviar com a tela bloqueada ou outro app à frente (ex.: navegação). Pode ficar "sem sinal" boa parte da viagem |
| R6 | ao vivo | Guardar um ponto a cada 20 s por 30 dias cria trilha (até ~1.440 por 8 h), embora só o último seja exibido |
| R7 | ao vivo | Viagem esquecida em uso rastreia sem fim e o prazo "após a conclusão" nunca começa |
| R8 | ao vivo | O mapa do observador pede tiles da área do veículo a terceiro no exterior |
| R9 | todos | Só `obter()` não basta: o vigilante lê requisições autorizadas e em uso. Cada recurso precisa de permissão própria |
| R10 | todos | Auditoria nova muda o marcador de atualização e recarrega telas; posições não podem gerar auditoria por linha |
| R11 | mensagens | A deduplicação atual avisaria só a primeira mensagem; um aviso por mensagem a todos os autorizadores gera enxurrada |
| R12 | avaliação | Com um veículo e um motorista, a média "do veículo" avalia a pessoa |
| R13 | avaliação | Evento `requisicao.*` no n8n levaria contatos e resumo por padrão: não seria mínimo |
| R14 | operação | Expurgo atual é mensal (30 dias viraria ~60) e o `pg_cron` pode não estar agendado |
| R15 | operação | Cada tabela nova bloqueia a limpeza pré-lançamento (LD004); `--build` antes do `db push` derruba a API |

Conflitos com o `CLAUDE.md` que precisam de aprovação antes da implementação: GPS fora do escopo da v1;
"sem `hora_chegada_prevista`" (o cálculo na leitura é compatível, mas merece uma linha); regra permanente do
webhook (mensagens e posições como exceção); autorizador passando a ver coordenadas (hoje só o admin);
expurgo frente a "sem DELETE físico".

## 4. Perguntas ao dono (com recomendação)

| # | Pergunta | Recomendação |
|---|---|---|
| P1 | "Chegada prevista" é ao destino ou à volta? | "Chegada prevista ao destino", sem "atrasada" após a saída |
| P2 | Base legal, texto do termo e relatório de impacto (RIPD)? | Obrigatório antes da Fase 4; nome neutro `ciencias_localizacao`, com finalidade e versão |
| P3 | Recusar ou revogar bloqueia a saída? | Não mexer em `motorista_localizacao`; o ao vivo nunca bloqueia |
| P4 | Os 30 dias contam de cada posição ou da conclusão? | De cada posição, com expurgo diário e teto de 12 h por viagem |
| P5 | Guardar histórico ou só o último ponto? | Só o último, apagado na chegada (exige exceção ao append-only). Se mantiver o histórico, declarar a finalidade |
| P6 | Autorizador vê a posição? | Confirmar por escrito (muda a regra atual); leitura auditada |
| P7 | Aceita o limite do PWA (R5)? | Decidir antes de investir na Fase 4 |
| P8 | Envio automático ou por toque? "Parar" vale para a viagem? | Automático só se o próprio motorista registrou a saída; "Parar" vale para a viagem |
| P9 | Nota vai ao n8n? | Não na v1; se for, `viagem.avaliada` sem contatos, resumo nem comentário |
| P10 | Mínimo para exibir média? | 5 avaliações |
| P11 | Mensagens: retenção, quem vê o texto ocultado, histórico na troca de motorista | Prazo definido; oculto mostra aviso sem texto; novo motorista vê desde a designação; antigo perde acesso |
| P12 | Nome da equipe nas mensagens ao solicitante? | Só o papel ("Equipe"), como hoje |
| P13 | Vigilante nas mensagens e no acompanhamento? | Fora |
| P14 | Corrigir já o aviso da seção 2? | Sim |

**Respostas do dono (29/11/2026):** P1: **chegada prevista ao destino** (saída mais a duração da ida); o veículo
continua liberado só no registro da chegada, na volta. P14: aviso da seção 2 corrigido. Sem situação de atraso.

**Fase 1 (29/11/2026):** flag, cálculo na API, webhook e testes prontos (migration `20261212120000`), sem commit. Falta a
tela, que depende do mockup. O dono pediu **Google Maps** em vez do provedor atual: em aberto, pode afetar a gravação
da duração usada aqui.

**Respostas e Fase 2 (29/11/2026):** P9: a nota **não** vai ao n8n. P10: média só com **5** avaliações. Banco e API
da avaliação prontos (migration `20261213120000`); telas (mockups 86 a 88) e painel agregado ficam para depois da
aprovação dos mockups, pois o front atual não desenha um painel novo. Ver `docs/avaliacao-viagem.md`.

**Respostas para a Fase 3 (29/11/2026, recomendações aceitas):** P11: mensagens guardadas por **12 meses**; a
ocultada mostra "Mensagem ocultada", sem o texto; na troca de motorista, o novo vê a partir da designação e o antigo
perde o acesso. P12: o solicitante vê só "Equipe". P13: vigilante fora. Comentário da avaliação: guardado por
**12 meses** (expurgo a implementar antes de fechar a Fase 2; a nota permanece).

**Respostas para a Fase 4 (29/11/2026, recomendações aceitas):** P3: recusar ou revogar não impede registrar a
saída. P4: 30 dias contados de cada posição, expurgo diário e teto de 12 h por viagem. P5: só o último ponto, apagado
na chegada. P6: o autorizador vê a posição, com leitura auditada (muda a regra atual; registrar no `CLAUDE.md` na
implementação). P8: envio automático só se o próprio motorista registrou a saída; "Parar" vale para a viagem.
**Em aberto:** P2 (base legal, texto do termo e RIPD definidos pela AGU) e P7 (aceitar que o envio pare com a tela
bloqueada).

## 5. Desenho

Comum: flag desligada recusa os endpoints; flags e tabelas fora da exportação; RLS deny-by-default,
`service_role` só `SELECT`, escrita por RPC; tabelas próprias (nunca coluna em `requisicoes`, que vai inteira ao
n8n); erros fixos; `acoes_permitidas`; rate limit por usuário; nada novo em BI, IA, relatórios, calendário e logs.

- **chegada_prevista:** exige `trajeto_mapa`. Função pura no backend lendo `duracao_s` em lote; `null` sem rota.
- **avaliacao_viagem:** tabela com `requisicao_id` único; RPC confere dono, conclusão e 7 dias pelo relógio do
  servidor; avalia o solicitante, qualquer que seja o papel; o motorista da viagem nunca vê; painel próprio só
  com contagem e média.
- **comunicacao_requisicao:** mensagens append-only e tabela separada de ocultação; escrita só com requisição
  aberta; dois tipos de notificação (equipe/solicitante e motorista), um não lido por requisição; marcador próprio
  `mensagens` na atualização de tela; push genérico.
- **acompanhamento_ao_vivo:** exige `trajeto_mapa` e `motorista`; RPC confere motorista atual, estado, aceite e
  intervalo; endpoint sem id na URL e sem log de acesso; leitura auditada no máximo a cada 10 min; rastreador no
  `layout.tsx`, batimento para carro parado e barra fixa com "Parar".

## 6. Fases e dependências

| Fase | Recurso | Depende de |
|---|---|---|
| 1 | chegada_prevista | Fase 3 do mapa; P1 |
| 2 | avaliacao_viagem | P9, P10 |
| 3 | comunicacao_requisicao | P11, P12, P13 |
| 4 | acompanhamento_ao_vivo | Fases 3 e 4 do mapa; P2 a P8; mockups |
| 5 | endurecimento | todas |

Telas só após o dono aprovar os mockups 85 a 97. Cada fase com migration: `db push` antes de `--build`.

## 7. Não confirmado

Estado do `cron.job` em produção; comportamento de Geolocation, Wake Lock e permissões em aparelhos reais;
configuração de logs do Postgres, CloudPanel e Cloudflare; backups; carga (estimada, não medida).
