# LGPD: localização do motorista e trajeto no mapa

Dois recursos opcionais, desligados por padrão: **Localização do motorista** (`localizacoes_viagem`, seções
seguintes) e **Trajeto no mapa** (`requisicoes_trajetos`, seção própria). Trajeto no mapa: o dono informou em
29/11/2026 que o parecer da AGU é favorável (referência e base legal **não informadas**). Localização do
motorista: base legal e parecer seguem **pendentes**.

## Política de retenção (localização do motorista)

- Latitude, longitude e precisão da saída/chegada registradas pelo motorista (recurso opcional
  "localização") ficam guardadas por **12 meses** (contados de `registrado_em`) e depois são **apagadas
  definitivamente**.
- Na tela, só o `admin` consulta essas coordenadas (via backend), e cada consulta gera auditoria
  (`localizacao_lida`). A auditoria nunca contém coordenadas. Há outras saídas: ver "Para onde as coordenadas
  também vão".
- **Base legal: a confirmar com a AGU** (encarregado/DPO e política de segurança) antes de produção. O prazo
  de 12 meses foi decisão do usuário do projeto e deve ser ratificado junto à base legal.
- Desligar o recurso não apaga dados; o expurgo por prazo vale independentemente do recurso estar ligado.

## Para onde as coordenadas também vão (localização do motorista)

Conferido no código. Nenhuma destas saídas gera `localizacao_lida`.

| Destino | O que vai | Controle | Retenção |
|---|---|---|---|
| n8n, em `requisicao.saida` e `requisicao.chegada` (`detalhes.localizacao`) | Latitude, longitude, precisão, quando e quem (id) do registro daquele momento | Só com o recurso ligado e registro gravado; exceção aprovada pelo dono ([payload-webhook-n8n.md](payload-webhook-n8n.md)) | Execuções do n8n: fora do expurgo de 12 meses; prazo **não confirmado** |
| Exportação de dados (JSON, só `admin`) | Todas as linhas de `localizacoes_viagem` | Auditoria `dados_exportados`, só contagens; o recurso ligado não é exigido | O arquivo fica com quem baixou, sem prazo |
| OpenStreetMap, no link "Abrir no mapa" do detalhe | Coordenadas na URL, abertas pelo navegador do admin | Só quando o admin toca no link | Do terceiro |

- **Importação:** preserva `registrado_em`. Linha vencida de um arquivo antigo volta ao banco e só sai no próximo
  expurgo mensal. Linha sem `registrado_em` recebe a data da importação, e o prazo recomeça.
- Os 12 meses valem só para o banco. Como o job é mensal, uma linha pode ficar até cerca de um mês além do prazo.
- Não vão a relatórios, calendário, IA, push, imagem compartilhada nem à view do BI.

## Como funciona (migration `20261114120000_localizacao_retencao_12_meses.sql`)

- A tabela continua append-only: UPDATE, TRUNCATE e DELETE direto são recusados (`AG003`), inclusive para
  `service_role`, que só tem SELECT.
- A única exceção é `public.expurgar_localizacoes_vencidas()`: `SECURITY DEFINER`, `search_path` vazio,
  `EXECUTE` apenas para `service_role`. Ela liga um marcador transacional restrito ao expurgo, apaga as
  linhas com mais de 12 meses (o gatilho ainda reconfere o piso de 12 meses linha a linha) e desliga o
  marcador.
- Cada execução (mesmo com 0 linhas) grava uma linha em `auditoria` (`acao = 'localizacao_expurgada'`,
  tabela `requisicoes`, sem registro nem ator) com `detalhes = {recurso, apagadas, corte}`. Retorna a
  contagem apagada.

## Agendamento (migration `20261116120100_agenda_expurgo_localizacoes.sql`)

- A migration agenda o job `expurgar-localizacoes` no `pg_cron`: **dia 1 de cada mês, 03:23 UTC** (00:23 em
  Brasília), comando `select public.expurgar_localizacoes_vencidas()`. O job roda com o papel que agendou
  (`postgres`, dono da função `SECURITY DEFINER` com `search_path` vazio); ninguém da API (`anon`,
  `authenticated`) executa a função.
- É condicional: se a extensão estiver instalada, agenda; se estiver só disponível, tenta instalar; se não der,
  apenas emite um aviso (NOTICE) e a migration segue sem falhar. É idempotente (reaplicar atualiza o job).
- Cada execução, mesmo com 0 linhas, grava uma linha de auditoria `localizacao_expurgada` (só contagem e corte).

### O que o admin precisa fazer (ação manual no painel)

1. Painel Supabase > Database > Extensions > habilitar **pg_cron** (se a migration não conseguiu).
2. Se a extensão foi habilitada **depois** do `db push`, rode no SQL Editor:

```sql
select cron.schedule('expurgar-localizacoes', '23 3 1 * *', 'select public.expurgar_localizacoes_vencidas()');
```

3. Conferir: `select jobname, schedule, active from cron.job;` e, depois da primeira execução,
   `select * from cron.job_run_details order by start_time desc limit 5;`.
4. Monitoramento: a ausência da linha mensal `localizacao_expurgada` em `auditoria` indica job parado (ainda
   não há alerta automático; definir o responsável).
5. Alternativa sem `pg_cron`: job no pipeline chamando a RPC com `service_role` (abaixo).

## Como acionar o expurgo manualmente

O SQL Editor do Supabase executa como dono (`postgres`); o caminho auditável para automação externa é a RPC
abaixo, chamada com `service_role` (backend ou pipeline):

```sql
select public.expurgar_localizacoes_vencidas();
```

Via API REST do Supabase: `POST /rest/v1/rpc/expurgar_localizacoes_vencidas` com a chave `service_role`
(somente em ambiente servidor; nunca no front).

## Trajeto no mapa (`trajeto_mapa`)

Funcionamento e operação: [trajeto-mapa.md](trajeto-mapa.md). **Parecer da AGU:** o dono informou em 29/11/2026
que é favorável; número de referência e base legal não foram informados (registrar aqui quando houver).

**Finalidade:** preencher o trajeto da requisição com origem, destino, distância e tempo estimados. Não há
rastreamento.

### Dados coletados e gravados

| Dado | Como é tratado |
|---|---|
| Posição do celular | Leitura única ao abrir o seletor sem origem; outra só pelo botão. Pode ser recusada: o usuário busca o endereço. Pode ser a **residência** |
| Origem | Gravada com 3 casas decimais (cerca de 110 m), antes de calcular a rota; o banco recusa mais precisão. Rótulo gerado pelo servidor: rua, bairro e cidade, sem número (ou o rótulo da sede) |
| Destino | **Exato** (até 6 casas), com o nome vindo da busca ou do toque no mapa. Pode ser residência. Aproximá-lo é decisão pendente |
| Rota | Distância, duração, geometria e nome do provedor |
| Texto `trajeto` | "Origem → Destino (X km, ~Y min)", em `requisicoes` |

A aproximação vale para a **gravação** e para a **rota**. O celular envia a posição exata ao backend, que a manda
à HeiGIT com 4 casas (cerca de 11 m) para obter o rótulo. Texto buscado, pontos e rotas ficam em memória do
backend por até 10 minutos (o cache é limpo ao desligar o recurso), sem vínculo com o usuário. Coordenadas e
texto buscado não vão a log nem à auditoria.

### Quem vê

Quem já pode ver a requisição: dono, autorizador, admin, vigilante (autorizadas, em uso e as concluídas que ele
registrou) e motorista designado. Mapa e coordenadas só no detalhe (`GET /api/requisicoes/<id>/trajeto-mapa`) e só
com o recurso ligado. Essa leitura **não** é auditada, ao contrário de `localizacao_lida`. A criação é
(`trajeto_mapa_registrado`, sem rótulos nem coordenadas).

### Para onde vai

| Destino | O que recebe | O que não recebe |
|---|---|---|
| HeiGIT (OpenRouteService, no exterior), chamada só pelo backend | Texto buscado; foco da busca (2 casas, cerca de 1 km; sem posição, a sede como configurada); posição ou ponto tocado (4 casas); origem (3 casas) e destino (5 casas) da rota | Nome, e-mail, id da requisição, IP do usuário |
| OpenFreeMap, chamado pelo navegador | **IP** do aparelho e **área vista**, que revela a região da origem e do destino | Dados da requisição, rota e marcadores (desenhados no aparelho) |
| Google (exterior), só ao tocar em "Abrir no Google Maps" no detalhe (exceção de 29/11/2026) | Coordenadas do destino na URL; IP e o que o próprio Google coletar de quem abre (a posição do aparelho, se a pessoa permitir lá) | Origem, rótulos, nome, id e rota |
| n8n, saída e chegada (`detalhes.trajeto_mapa`) | Rótulos, distância, duração e provedor | Coordenadas e geometria |
| n8n, todo evento de requisição (`resumo.trajeto`) | Texto `trajeto` | Coordenadas e geometria |
| BI (`bi.vw_viagens`) | Texto `trajeto` e nome do solicitante das viagens concluídas | Coordenadas e geometria |
| Imagem compartilhada, exportação de dados (JSON) e relatórios com "Incluir trajeto" | Texto `trajeto` | Coordenadas, geometria e a tabela `requisicoes_trajetos` |
| Calendário, IA e push | Nada | Tudo |

No detalhe, o mapa só carrega após "Ver mapa", com aviso sobre o OpenFreeMap. Na **nova requisição** ele carrega
ao abrir o seletor, **sem esse aviso** na tela (lacuna a avaliar no parecer).

### Retenção

- `requisicoes_trajetos`: 12 meses de `registrado_em`, expurgo mensal (`expurgar_trajetos_vencidos()`, job
  `expurgar-trajetos`, dia 1, 03:33 UTC), auditado em `trajeto_mapa_expurgado` (contagem e corte). Vale com o
  recurso desligado. Se o `pg_cron` não existir no `db push`, o job **não é criado** (só um aviso).
- **O texto `trajeto` sobrevive ao expurgo**, sem prazo, com os nomes da origem e do destino. Cópias no n8n e em
  arquivos exportados também não são expurgadas.
- Desligar o recurso esconde o mapa e omite o bloco do n8n; não apaga nada.

### Termos da HeiGIT

Segundo o FAQ e o fórum oficiais (lidos por trecho na Fase 0), os termos **proíbem enviar dados pessoais** e não
há acordo de tratamento (DPA). Posição do celular e endereço digitado podem ser dado pessoal. O texto integral dos
termos, a retenção da HeiGIT, a permissão para guardar rotas e a licença dos resultados **não foram confirmados**.
A política de privacidade e a retenção do OpenFreeMap também não.

## Pendências (decisão da AGU, fora do código)

Trajeto no mapa:

- Parecer do encarregado: base legal, transferência internacional (HeiGIT e OpenFreeMap), compatibilidade com os
  termos da HeiGIT, envio da posição com 4 casas e prazo de 12 meses.
- Decidir: aproximar ou não o destino residencial; prazo do texto `trajeto`; aviso do OpenFreeMap na nova
  requisição; auditoria da leitura do mapa.
- Definir quem confere a linha mensal `trajeto_mapa_expurgado`.

Localização do motorista:

- Incluir no parecer as saídas da tabela "Para onde as coordenadas também vão" e o prazo das execuções do n8n.

- **Base legal e prazo**: ratificar com o encarregado/DPO da AGU a base legal (LGPD art. 7º/11) e confirmar o
  prazo de 12 meses. Enquanto isso não ocorrer, o recurso de localização não deve ir para produção.
- Definir quem monitora a linha de auditoria `localizacao_expurgada`.
