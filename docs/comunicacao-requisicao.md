# Mensagens na requisição (`comunicacao_requisicao`)

Recurso opcional, desligado por padrão, sem dependências. Aprovação da AGU informada pelo dono em 28/11/2026, sem
número de referência. Estado: **banco e API; a tela aguarda os mockups.**

## Regras

- Participam: o solicitante da requisição, autorizadores, admin e o motorista **designado atual** (com o recurso
  Motorista ligado), que vê só a partir da própria designação. Na troca, o anterior perde o acesso. Vigilante fora,
  mesmo quando é o solicitante.
- Envio só com a requisição solicitada, autorizada ou em uso; depois, só leitura. Texto puro de até 500
  caracteres, sem anexos.
- Não se edita nem se apaga. O admin pode **ocultar**: aparece "Mensagem ocultada", sem o texto, para todos.
- Desligar o recurso esconde, não apaga.

## API

| Rota | Quem | Resposta |
|---|---|---|
| `GET /api/requisicoes/<id>/mensagens` | participante | até as 200 mais recentes, sem cache |
| `POST /api/requisicoes/<id>/mensagens` (`{"texto": "..."}`) | participante, requisição aberta | 201, lista atualizada |
| `POST /api/mensagens/<id>/ocultar` | admin | 200, lista atualizada |

O detalhe da requisição traz a ação `ver_mensagens`. Envio limitado a 10 por minuto e 100 por hora por usuário.
Quem não é da equipe vê a equipe só como "Equipe".

## LGPD

| Ponto | Como é tratado |
|---|---|
| Para onde vai o texto | Só o banco e quem participa. **Nunca** n8n, push, e-mail, IA, relatórios, calendário, BI, auditoria ou logs |
| Avisos | Sino e push genéricos, no máximo um não lido por pessoa e requisição |
| Auditoria | Ocultação (`mensagem_ocultada`, sem texto) e expurgo (`mensagem_expurgada`, só contagens). O envio não gera linha |
| Retenção | 12 meses (`expurgar_mensagens()`, job mensal `expurgar-mensagens`). Sem `pg_cron` no `db push`, o job não é criado |
| Exportação/importação | Flag e tabelas ficam fora |
| Limpeza pré-lançamento | As tabelas são apagadas sempre |

Texto livre pode conter dado pessoal: a tela deve orientar a não escrever dados sensíveis.

Limitação: motorista designado em dado importado, sem o registro da designação, não acessa a conversa.
