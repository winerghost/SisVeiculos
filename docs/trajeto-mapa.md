# Trajeto no mapa (`trajeto_mapa`)

Recurso opcional, desligado por padrão. LGPD: [lgpd-localizacao.md](lgpd-localizacao.md). Decisões:
[fase0-mapa-trajeto.md](fase0-mapa-trajeto.md). Parecer da AGU: o dono informou em 29/11/2026 que é favorável (referência não informada).

## Como funciona

1. Em Nova requisição, o bloco Trajeto substitui o campo de texto. Ao abrir o seletor sem origem, o celular lê a
   posição uma vez; o usuário pode trocar a origem, buscar (botão "Buscar") ou tocar no mapa. Leitura com erro
   acima de 1 km não vira origem, só orienta a busca.
2. O navegador consulta só o backend (`POST /api/mapa/buscar`, `/reverter`, `/rota` e `GET /api/mapa/config`),
   que chama o OpenRouteService em `api.heigit.org` (URL fixa no código). O mapa de fundo vem de
   `tiles.openfreemap.org`, direto para o navegador.
3. No envio vão só origem e destino. O backend recalcula a rota, gera o rótulo da origem e o texto `trajeto`, e
   grava requisição e trajeto na mesma transação (`criar_requisicao_com_trajeto`).
4. O detalhe mostra o mapa, após "Ver mapa", se a API devolver `ver_trajeto_mapa`. A mesma seção tem o link "Abrir
   no Google Maps" (rota até o destino, sem chave): só ao toque o Google recebe as coordenadas do destino.

Com o mapa indisponível **constatado pelo servidor**, o campo de texto aparece e a requisição nasce sem mapa.
Desligado, volta o campo de texto, o mapa já gravado some da tela e nada é apagado. O modo é fixado ao abrir o
formulário.

Limites fixos no código: destino a até 500 km, busca só no Brasil, 5 resultados, consulta de 3 a 150 caracteres.

## Configuração (`.env` do backend; `docker compose up -d`, sem build)

| Variável | Uso |
|---|---|
| `ORS_API_KEY` | **Segredo**, só no backend (conta HeiGIT). Sem ela o admin não consegue ligar o recurso |
| `MAPA_PROVEDOR` | Nome da allowlist; vazio = `openrouteservice` (único). Nunca URL |
| `MAPA_SEDE_ROTULO`, `MAPA_SEDE_LAT`, `MAPA_SEDE_LON` | Opcionais, as três ou nenhuma. Origem reserva e foco da busca quando não há posição |
| `MAPA_LIMITE_USUARIO_MINUTO` (20), `MAPA_LIMITE_USUARIO_DIA` (150) | Por usuário, somando busca, reverso e rota; a criação com mapa tem contador próprio com os mesmos limites |
| `MAPA_TETO_DIARIO_BUSCA`, `_REVERSO`, `_ROTA` (1500 cada) | Teto global por dia (UTC). Manter abaixo da cota da conta (**não confirmada**) |

Provedor desconhecido, chave malformada ou sede incompleta impedem o backend de subir em produção. Limite ou teto
não numérico volta ao padrão; fora da faixa é ajustado ao limite da faixa.

## Como ligar (checklist)

1. [x] Parecer do encarregado da AGU favorável (informado pelo dono em 29/11/2026; registrar a referência).
2. [ ] Quatro migrations aplicadas **antes** do `--build`: `20261210120000`, `20261211120000`, `20261211120100` e
   `20261211120200` (ver [deploy-vps.md](deploy-vps.md)).
3. [ ] Job do expurgo ativo (uma linha, `active = true`):

   ```sql
   select jobname, schedule, active from cron.job where jobname = 'expurgar-trajetos';
   ```

   Sem linha, com o `pg_cron` habilitado:

   ```sql
   select cron.schedule('expurgar-trajetos', '33 3 1 * *', 'select public.expurgar_trajetos_vencidos()');
   ```

   Depois do primeiro dia 1, conferir `cron.job_run_details` e a auditoria `trajeto_mapa_expurgado`.
4. [ ] `ORS_API_KEY` no `.env`, de conta ligada a responsável institucional (titular **a definir**).
5. [ ] Servidor de produção com saída HTTPS para `api.heigit.org`.
6. [ ] Admin liga em Configurações (vai para a auditoria).
7. [ ] Teste em celular real, pelo domínio https: permitir e negar a localização, buscar, tocar no mapa, enviar,
   ver o detalhe, e conferir o console sem erro de CSP. **Ainda não feito.**

## Operação e erros

| Sintoma (código) | Causa | O que fazer |
|---|---|---|
| 503 `mapa_indisponivel` | Sem chave, chave recusada, cota, rede, prazo (5 s; rota 8 s), teto do dia ou disjuntor (3 falhas seguidas abrem por 60 s) | Ver log `mapa_falha operacao=... motivo=...`; o texto livre é aceito, exceto em falha interna |
| 503 `mapa_ocupado` | 3 chamadas simultâneas já em curso | Tentar de novo |
| 429 `consulta_em_curso` ou limite de taxa | Consulta anterior do usuário em andamento ou limite atingido | Aguardar |
| 422 `rota_nao_encontrada`, `consulta_recusada` | Pontos ou texto sem resultado | Escolher outro ponto |
| 400 `distancia_maxima_excedida`, `trajeto_mapa_obrigatorio` | Acima de 500 km; envio sem pontos com o mapa disponível | Corrigir no formulário |
| 503 `trajeto_texto_necessario` | Mapa indisponível e nenhum texto enviado | Descrever o trajeto |
| Configurações: `mapa_nao_configurado` | Sem `ORS_API_KEY` válida | Preencher o `.env` e `docker compose up -d` |
| Fundo do mapa não aparece | Sem WebGL2, OpenFreeMap fora ou CSP | Busca e lista seguem funcionando |

Uma chave recusada (`motivo=auth`) ou o teto do dia (log `mapa_teto_diario`) não param as solicitações, só as
deixam sem mapa: acompanhe os logs. Eles nunca trazem texto buscado nem coordenadas.

Trocar a chave: `.env` e `docker compose up -d`. Desligar em Configurações limpa o cache em memória.

## Limitações conhecidas

- Contadores, teto e cache em memória, com 1 worker: reiniciar zera o teto do dia.
- O rótulo do destino vem do cliente e não é conferido com o ponto (D5); só se recusam coordenadas e links.
- Rota para `driving-car`, sem trânsito: distância e tempo são estimativas. Sem autocomplete nem paradas.
- Sem WebGL2 não há mapa. Sem edição do trajeto depois de enviado.
- Serviços gratuitos, sem SLA.
- Os e2e usam mapa simulado e rodam sem os cabeçalhos do nginx: não provam o CSP.
- Flag e tabela ficam fora da exportação/importação de dados.

## Pendências em aberto

- Referência do parecer, base legal e decisões de [lgpd-localizacao.md](lgpd-localizacao.md), inclusive o destino exato.
- Confirmar o formato do cabeçalho `Authorization` no host novo (marcado PENDENTE em `provedores.py`) com uma
  chamada real, e a qualidade da busca na região.
- Termos, cota, retenção e licença da HeiGIT; plano e titular da conta (D11).
- Aplicação das migrations e estado do `cron.job` em produção: **não verificados**.
- Teste em celular, CSP na imagem nginx real e recaptura dos mockups 81-84.
