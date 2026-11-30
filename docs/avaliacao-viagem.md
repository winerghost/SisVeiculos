# Avaliação da viagem (`avaliacao_viagem`)

Recurso opcional, desligado por padrão, sem dependências. Aprovação da AGU informada pelo dono em 28/11/2026, sem
número de referência. Estado: **banco e API prontos; telas e painel agregado aguardam os mockups 86 a 88.**

## Regras

- Só o solicitante da requisição **concluída** avalia, **uma vez**, em até **7 dias** após a chegada registrada
  (relógio do servidor; o banco reconfere).
- Nota inteira de 1 a 5 e comentário opcional de até 300 caracteres (sem caracteres de controle; quebra de linha
  permitida). A avaliação é da viagem e do veículo: a tela deve orientar a não citar nomes.
- Append-only: não se edita nem se apaga. Desligar o recurso esconde, não apaga.

## API

- `POST /api/requisicoes/<id>/avaliacao` com `{"nota": 4, "comentario": "..."}`: `201` com a requisição.
  Erros: `404 recurso_desligado`, `404 nao_encontrado` (alheia), `403 sem_permissao` (equipe que não é a dona),
  `409 transicao_invalida` (não concluída), `409 avaliacao_prazo_encerrado`, `409 viagem_ja_avaliada`,
  `400 requisicao_invalida`.
- Detalhe da requisição: `avaliacao` (`nota`, `comentario`, `registrada_em` ou `null`), `avaliacao_ate` (só para
  quem ainda pode avaliar) e a ação `avaliar_viagem` em `acoes_permitidas`. Nas listas os dois campos vêm `null`.

## LGPD

| Ponto | Como é tratado |
|---|---|
| Quem vê | O solicitante (a própria), autorizador e admin. O **motorista da viagem nunca vê**, mesmo sendo autorizador ou admin. Vigilante não vê |
| Para onde vai | Só o banco. **Nunca** n8n (decisão do dono, 29/11/2026), IA, relatórios, calendário, push, imagem compartilhada, BI ou logs |
| Auditoria | `viagem_avaliada` com quem e qual requisição, sem nota nem comentário |
| Exportação/importação | Flag e tabela `avaliacoes_viagem` ficam fora |
| Retenção | **Comentário: 12 meses** (decisão do dono, 29/11/2026); depois disso vira vazio por expurgo mensal (`expurgar_comentarios_avaliacao()`, job `expurgar-comentarios-avaliacao`, auditado só com contagem). A nota permanece. Sem `pg_cron` no `db push`, o job não é criado |
| Limpeza pré-lançamento | A tabela é apagada sempre |

Limitação: com um só veículo e um motorista, a média do veículo tende a refletir a pessoa. O painel agregado só
mostrará média com **5 avaliações ou mais**; autorizador e admin continuam vendo cada nota no detalhe.
