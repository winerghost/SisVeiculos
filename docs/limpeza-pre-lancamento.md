# Limpeza dos dados de teste antes do lançamento

Guia para quem **não é técnico**. Serve para apagar, **uma única vez**, os dados fictícios usados nos testes em produção e deixar o sistema limpo para os dados reais.

Versão em PDF para imprimir: [`docs/limpeza-geral-producao.pdf`](limpeza-geral-producao.pdf) (gerada de `limpeza-geral-producao.html`). Atenção: se o PDF tiver data anterior a **23/11/2026**, ele está desatualizado. Vale este arquivo até o PDF ser gerado de novo.

São duas ferramentas, **sempre nesta ordem**:

1. **SQL** (`supabase/ops/limpar_dados_de_teste.sql`), colado no SQL Editor do Supabase: apaga as **linhas do banco**.
2. **Storage** (`python -m app.ops.limpar_storage`), rodado no container do backend na VPS: apaga os **arquivos** (fotos). O SQL não mexe em arquivos.

A ordem agora é **imposta pela ferramenta**: se o banco ainda tiver requisições ou fotos de checklist, a execução do Storage **recusa** e manda rodar o SQL antes. No modo B ela também recusa se ainda existir conta que não é admin ativo (sinal de que o SQL do modo B não rodou).

As duas começam em **ensaio** (mostram contagens e não apagam nada) e só apagam com uma frase de confirmação que inclui o ref do projeto, `ofwvoztarroglekfwohs`.

> **ATENÇÃO**
> - Use **somente antes do uso real**. **NUNCA** rode depois que o sistema tiver dados verdadeiros.
> - O script **não sabe distinguir** dado real de dado fictício. As travas só protegem contra engano de operação. Quem garante que tudo é fictício é o **dono do projeto, por escrito** (passo 1).
> - Isto é uma **EXCEÇÃO ÚNICA, pré-lançamento**, à regra "sem DELETE físico / auditoria append-only", aplicada sobre **dados fictícios**, com os gatilhos de proteção religados e conferidos no fim. Não é função do sistema nem migration.
> - Depois da execução real **não há desfazer pelo script**. Por isso: **backup obrigatório** (passo 2) e **ensaio** antes de apagar.

## Escolha o modo

Antes de começar, decida **um** dos dois modos. Ele vale para o SQL **e** para o Storage.

| | **Modo A: manter usuários** (padrão) | **Modo B: só admins** |
|---|---|---|
| Para quê | As contas criadas nos testes já são as pessoas reais | As contas de teste devem sumir; ficam só os admins |
| Contas (`perfis` + Auth) | Todas ficam | Ficam **só os admins ativos**; as demais são apagadas (perfil e conta do Auth) |
| Convites | Ficam | **Todos** são apagados |
| Fotos de perfil, push, passkeys | Ficam | Ficam só as dos admins ativos |
| No SQL | `v_manter_usuarios := true` (já vem assim) | `v_manter_usuarios := false` |
| Frase do SQL | termina em `E AUDITORIA` (padrão) | termina em `E USUARIOS` |
| No Storage | `--executar` | `--executar --apagar-usuarios` |

No modo B o SQL **recusa** se não houver ao menos 1 admin ativo (LD008). No modo B, **mantenha a auditoria apagada** (o padrão): se você preservar a auditoria, ela aponta para as contas que seriam apagadas e o script recusa (LD009).

No modo B o Storage também confere o banco: ele **recusa** se não houver admin ativo ou se ainda existir alguma conta que não seja admin ativo. Isso impede o erro de rodar o Storage no modo B depois de um SQL no modo A, que apagaria a foto atual de pessoas reais.

Use o **mesmo modo** no ensaio e na execução, e no SQL e no Storage: o número do ensaio muda conforme o modo.

## O que é apagado e o que fica

| Sempre apagado (dado operacional dos testes) | Sempre mantido (cadastro e configuração) |
|---|---|
| Requisições (`requisicoes`) e arquivadas (`requisicoes_arquivadas`) | Veículos (`veiculos`), inclusive o km atual |
| Checklists e fotos de checklist (`checklists`, `checklist_fotos`) | Configurações (`configuracoes`) |
| Notificações (`notificacoes`) | Configurações da IA (`ia_configuracoes`) |
| Localizações de viagem (`localizacoes_viagem`) | Saudações (`saudacoes`) |
| Trajetos no mapa (`requisicoes_trajetos`) | |
| Avaliações de viagem (`avaliacoes_viagem`) | |
| Mensagens e ocultações (`mensagens_requisicao`, `mensagens_ocultacoes`) | |
| Envios de relatório por e-mail (`envios_email`) | |
| Uso de IA (`ia_uso`) | |
| Acessos de login (`acessos_login`) | |
| Desafios e reautenticações de passkey (`desafios_webauthn`, `reautenticacoes_webauthn`) | |
| **Auditoria** (padrão; ver abaixo) | |

Depende do modo (tabela acima): `perfis`, contas do Auth (`auth.users`), `convites`, `perfil_fotos`, `push_inscricoes`, `credenciais_webauthn`.

**Classificação:** as 25 tabelas de `public` estão classificadas. O script agora também olha **fora de `public`**: se existir uma tabela comum ou uma "view materializada" (cópia guardada de dados) nos schemas `bi` ou `privado`, ou uma view materializada em `public`, ele **recusa** (LD004). Em outras palavras: toda tabela fora dos schemas do próprio Supabase tem de estar classificada, para que nenhuma cópia dos dados de teste escape. Se aparecer essa recusa, não force: avise quem mantém o sistema.

**Auditoria:** é **apagada por padrão** (`v_apagar_auditoria := true`). Depois da execução real sobra **1 linha**: o registro da própria limpeza (só contagens, sem dado pessoal). Com isso some também o histórico de como as contas reais nasceram (`admin_semeado`, `perfil_criado`, trocas de papel e de telefone). No **modo A**, as contas que ficam são de pessoas reais: pense em **manter** a auditoria (`v_apagar_auditoria := false`; a frase muda junto, ver passo 8). Essa escolha é do dono do projeto e ainda está em aberto.

**Números de sequência não reiniciam:** depois da limpeza, os números internos (por exemplo, o id da auditoria) **continuam de onde estavam**, e não voltam para 1. É de propósito: o sistema usa esse número para avisar os aparelhos de que há atualização, e reiniciar poderia deixar aparelhos sem atualizar. Não "conserte" isso.

**Arquivos (Storage):**
- Bucket `checklists`: esvaziado. A execução **só roda se o banco já estiver limpo** (nenhuma requisição e nenhuma foto de checklist registrada); senão recusa.
- Bucket `avatares` (fotos de perfil): no modo A fica só a **foto atual** de cada pessoa; somem as fotos já trocadas ou removidas, os arquivos órfãos (sem registro em `perfil_fotos`) e os envios temporários com mais de 1 hora. No modo B fica só a foto atual dos admins ativos.
- Envios temporários **recentes** (de alguém que está trocando a foto naquele momento) **não** são apagados: só os que já têm mais de 1 hora.
- Logo antes de apagar, depois de você digitar a frase, a ferramenta **relê** quais fotos são as atuais e tira do plano qualquer foto que tenha virado atual no meio do caminho.
- Qualquer outro bucket: só aparece na contagem, **nunca** é apagado.

**Fora do escopo do script** (não são apagados por ele):
- `pg_cron`/jobs agendados, as funções de expurgo e os gatilhos de TRUNCATE (não são tocados).
- **Looker Studio** (cache, extrações, PDFs e envios agendados): passo manual 13.
- **n8n** (histórico de execuções, controle de repetição, mensagens e planilhas): passo manual 14. Mensagens de WhatsApp e e-mails já enviados não podem ser apagados pelo sistema.
- **Backups do Supabase** de antes da limpeza: continuam com os dados de teste até expirarem pela retenção do plano.
- Logs do provedor de e-mail (SMTP), logs de Auth e API do Supabase e inscrições de push nos serviços do navegador (só avisos genéricos): expiram pela retenção de cada provedor.

## Passo a passo

### 1. Confirmação por escrito: nada é real
Antes de tudo, o **dono do projeto** confirma por escrito (mensagem ou ata assinada) que:
- **todas** as requisições e viagens hoje no banco são **fictícias** (na última conferência eram 61 requisições e 46 viagens concluídas);
- **nenhum relatório ou painel** (Looker Studio/BI) usa esses dados como reais.

Se houver **qualquer** dado real, **não rode**. Lacre o banco (passo 15) e trate o caso à parte com quem mantém o sistema.

Comece aqui uma **ata da limpeza** (pode ser um documento simples): data, responsável, modo escolhido, números do ensaio e da execução, e a data marcada para descartar o backup (passo 2). Sem nomes, e-mails ou outros dados pessoais dos testes.

### 2. Backup cifrado (obrigatório)
O backup é **obrigatório**, mesmo que exista backup diário no painel: a auditoria apagada não volta de outro jeito.

1. Confira que está no projeto certo: o endereço do painel deve ter `ofwvoztarroglekfwohs` (`supabase.com/dashboard/project/ofwvoztarroglekfwohs`). Se for outro, pare.
2. Em **Database > Backups**, veja se há backup recente (só existe nos planos **pagos**).
3. Peça a quem mantém o sistema uma **cópia do banco** (pg_dump/export) feita agora.

Esse arquivo tem **todo** o dado pessoal e credenciais (e-mails, senhas cifradas, sessões, telefones, localizações, auditoria). Trate como segredo:
- **cifrado** (por exemplo, com `age` ou `gpg`, chave do responsável), nunca em claro;
- guardado **fora da VPS, fora do repositório e fora de nuvem pessoal**, com acesso só do responsável;
- com **data de descarte marcada** na ata (por exemplo, 30 dias depois do lançamento validado) e o descarte registrado na ata quando for feito (passo 16).

Lembre: os backups automáticos e a recuperação por data (PITR) do Supabase de antes da limpeza **continuam com os dados de teste** até expirarem. Depois do lançamento, **não restaure** um backup de antes da limpeza sem fazer uma nova limpeza.

### 3. Migrations e VPS atualizadas
Confira que **todas as migrations do repositório estão aplicadas** no banco, inclusive as do trajeto no mapa (`20261211120000`, `20261211120100` e `20261211120200`). Sem elas o script recusa (LD004):

1. **Antes de qualquer `db push`**, o dono revisa e **commita sem editar** as 5 migrations de BI que estão no banco mas ainda não estão no git (`20261121235930`, `20261122001018`, `20261122003423`, `20261123140254`, `20261123143344`). Sem isso, o `supabase db push` do pipeline **falha** (ele encontra no banco versões que não existem no repositório).
2. Quem mantém o sistema confere com `supabase migration list` (pelo pipeline ou no computador dele, **nunca** pela VPS) que não há nada pendente. Se houver, rode `supabase db push` pelo pipeline.
3. Na VPS: `git pull` e `docker compose up -d --build`. O `--build` é necessário porque a ferramenta de Storage mudou (novas recusas) e vem dentro da imagem do backend.

Se faltar migration, o SQL recusa com `ESTRUTURA INESPERADA` (LD004). Sem a `20261129120000_ops_banco_lacrado`, o ensaio do Storage mostra `AVISO: não foi possível ler o lacre do banco` e a execução **recusa**.

### 4. Escolha o horário
- Avise os usuários: o sistema fica fora do ar alguns minutos.
- **Não rode entre 00:10 e 00:50 (horário de Brasília).** Nessa janela o banco roda sozinho as limpezas automáticas (expurgos agendados). Parar o backend não para essas tarefas, e elas podem fazer a limpeza esperar ou desistir por tempo (`lock timeout`). É seguro (nada é apagado pela metade), mas confunde.
- Opcional, só leitura: quem mantém o sistema pode conferir as tarefas agendadas com `select jobname, schedule from cron.job;`. As migrations preveem 7 (a mais nova é `expurgar-mensagens`); na última conferência, antes dela, havia só 2. Isso não impede a limpeza, mas deve ser tratado à parte (migration nova).

### 5. Desligue a leitura do Looker
No SQL Editor (nova consulta), rode:

```
alter role looker_reader nologin;
```

O usuário só de leitura do Looker Studio deixa de entrar durante a limpeza. Ele volta no passo 13.

### 6. Pare o backend
Na VPS, na pasta do projeto: `docker compose stop backend`.

O script trava as tabelas por instantes (o ensaio também). Se alguém estiver usando o sistema, ele espera 15 s e **desfaz tudo com segurança** (erro `lock timeout`); é só tentar de novo. O backend fica parado **só durante o ensaio e a execução do SQL**.

### 7. Ensaio do SQL
1. No painel: **SQL Editor** > **New query**.
2. Abra `supabase/ops/limpar_dados_de_teste.sql`, copie **tudo** e cole.
3. Se for o **modo B**, mude só `v_manter_usuarios := false`. No modo A não mude nada (ou só `v_apagar_auditoria := false`, se decidiu manter a auditoria).
4. Clique em **Run**.
5. Aparece uma mensagem de **erro** começando por `ENSAIO: nada foi apagado`. É o esperado. Nela há:
   - em destaque: `*** COPIE ESTE NUMERO PARA v_confere_total: N ***`;
   - o **modo** usado e se a auditoria será apagada;
   - quantas linhas seriam apagadas em cada tabela e quantas ficam;
   - quantas contas seriam apagadas e quantas mantidas;
   - quantos arquivos há em cada bucket (só leitura; o número pode ser um pouco diferente do Storage, que não conta os arquivos vazios de pasta).
6. **Copie ou fotografe essa mensagem** e anote o número na ata.

Confira: os números fazem sentido para os seus testes? No modo B, o número de contas mantidas é o de admins que você espera? Se algo parecer errado, **não continue**.

### 8. Execução do SQL
No topo do arquivo (na mesma consulta, mantendo o `v_manter_usuarios` e o `v_apagar_auditoria` do ensaio), mude **somente** estas linhas (o número é o do ensaio):

```
v_executar         boolean := true;
v_confirmacao      text    := '<frase da tabela abaixo>';
v_confere_total    int     := N;   -- o número copiado do ensaio
```

| Modo | Auditoria | Frase exata |
|---|---|---|
| A (manter usuários) | apagar (padrão) | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E AUDITORIA` |
| A (manter usuários) | manter (`v_apagar_auditoria := false`) | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs` |
| B (só admins) | apagar (padrão) | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E AUDITORIA E USUARIOS` |
| B (só admins) | manter (`v_apagar_auditoria := false`) | `APAGAR DADOS DE TESTE ofwvoztarroglekfwohs E USUARIOS` (normalmente recusa com LD009) |

Ou seja: a frase diz o que será apagado. Se a frase não bater com os parâmetros, o script recusa (LD003).

Clique em **Run**. Se o Studio mostrar aviso sobre `DELETE`, confirme.

O número do ensaio só vale naquele momento: qualquer linha nova nas tabelas do escopo o invalida (LD007). Por isso o backend deve estar parado.

Deu certo quando não aparece erro e o resultado final mostra:
- uma linha **`MODO`** no topo, com o modo e o que foi feito com a auditoria (confira que é o modo escolhido);
- **0** em todas as tabelas "sempre apagadas";
- `auditoria` com **1** (ou as linhas de antes **+1**, se você manteve a auditoria);
- as tabelas mantidas com as mesmas quantidades do ensaio (no modo B, `perfis` com o número de admins ativos e `convites` com 0).

**Copie/fotografe o resultado** e anote na ata.

Opcional: `v_lacrar := true` já grava o lacre (passo 15) ao fim da execução. Use só se esta for a limpeza final e o lançamento for imediato.

### 9. Religue o backend
`docker compose start backend`. A ferramenta de Storage roda **dentro** do backend, então ele precisa estar no ar. Espere ficar saudável (`docker compose ps` mostra `healthy`).

### 10. Ensaio do Storage
Na VPS, na pasta do projeto:

- Modo A: `docker compose exec backend python -m app.ops.limpar_storage`
- Modo B: `docker compose exec backend python -m app.ops.limpar_storage --apagar-usuarios`

Mostra só **contagens** por bucket (quantos arquivos seriam apagados e quantos ficam). Não apaga nada. Nunca mostra segredos, links ou nomes de arquivo. Confira se os números fazem sentido.

Se aparecer `AVISO (a execução seria recusada): ...`, o ensaio já está dizendo que a execução vai recusar (por exemplo, o SQL ainda não rodou ou rodou em outro modo). Resolva o motivo antes do passo 11.

### 11. Execução do Storage
Repita o comando do mesmo modo com `--executar`:

- Modo A: `docker compose exec backend python -m app.ops.limpar_storage --executar`
- Modo B: `docker compose exec backend python -m app.ops.limpar_storage --executar --apagar-usuarios`

Ele pede a frase: digite exatamente `APAGAR ARQUIVOS ofwvoztarroglekfwohs` e tecle Enter (a mesma nos dois modos). Frase errada: recusa e não apaga nada.

A ferramenta **recusa sozinha**, sem apagar nada, se:
- o banco estiver lacrado, ou o lacre não puder ser conferido;
- não for possível conferir o estado do banco (mensagem `não foi possível conferir o estado do banco`);
- o banco ainda tiver **requisições ou fotos de checklist** registradas (o SQL não rodou, ou só rodou o ensaio). Rode antes a execução do SQL (passo 8);
- no modo B: não houver admin ativo, ou ainda existir **conta que não é admin ativo** (o SQL do modo B não rodou, ou rodou no modo A). Rode o SQL no modo B ou use o Storage no modo A.

No fim aparece `CONCLUÍDO`. A conferência final olha **só o que estava no plano**. Linhas `INFO:` (arquivo que virou foto atual e foi mantido, ou arquivo novo que surgiu durante a limpeza) são informação e **não** são erro.

### 12. Conferência
- Entre no sistema com o administrador real. A lista de requisições deve estar vazia e o veículo, livre.
- No modo A, confira que as contas reais continuam entrando. No modo B, só os admins existem; cadastre (convide) os usuários reais a partir daqui.
- Rode de novo o **ensaio** do Storage (passo 10): `checklists` deve mostrar 0 a apagar. Em `avatares` pode sobrar algum envio temporário recente; é normal.
- Normal: `acessos_login`, `auditoria` e `notificacoes` ganham linhas novas por causa do seu login e do uso. Se rodar o SQL de novo como ensaio, os números não serão zero por isso.

### 13. BI / Looker Studio
1. Troque a senha do `looker_reader` (painel do Supabase ou SQL Editor). A senha nova **não** vai para o git, para snippet salvo, para print nem para este guia ou a ata.
2. Religue o login: no SQL Editor, `alter role looker_reader login;`.
3. No Looker Studio, atualize a fonte de dados com a senha nova e **atualize os dados** de cada fonte. Confira que o painel mostra **0 viagens**.
4. Apague no Looker as **extrações** de dados, os **PDFs** e os **envios agendados por e-mail** que tenham dados de teste. Peça a quem baixou relatórios de teste que apague as cópias.

O script não alcança nada disso: o que fica guardado no Google só sai por este passo.

### 14. n8n
No n8n (workflow SisVeiculo), com quem administra o n8n:
1. Apague as **execuções** do workflow até a data da limpeza (elas guardam os dados completos de cada evento de teste: nomes, e-mails, telefones, trajetos, km, localização, checklist).
2. Zere o **controle de repetição** do nó "Verificar assinatura" (os ids de evento guardados). É seguro: os ids novos nunca repetem os antigos.
3. Limpe os **destinos** (planilhas, mensagens) que tenham dados de teste, onde for possível.
4. Confira que a **retenção** de execuções está ligada (as antigas são apagadas sozinhas depois de um prazo).

Mensagens de WhatsApp e e-mails já enviados não podem ser apagados pelo sistema.

### 15. Lacre no lançamento
O lacre faz o banco **recusar** a limpeza (SQL e Storage) daí em diante.
1. SQL Editor > nova consulta, cole `supabase/ops/lacrar_producao.sql`.
2. Mude `v_confirmacao` para `'LACRAR PRODUCAO ofwvoztarroglekfwohs'` e clique em **Run**.
3. O resultado mostra `sisveiculos:lacrado` e o comentário anterior substituído. Só o comentário padrão (`default administrative connection database`) ou vazio é substituído; qualquer outro, inclusive `sisveiculos:descartavel`, faz o script recusar.

Mesmo sem lacre, assim que entrar a primeira requisição real a execução do Storage passa a recusar (passo 11). O lacre continua necessário: ele também trava o SQL.

**Limites do lacre:** protege contra **erro e esquecimento**, não contra má-fé (o dono do banco desfaz com um `COMMENT`). O comentário pode **se perder** em restore de backup ou recriação do projeto; depois de um restore, confira:
`select shobj_description(oid, 'pg_database') from pg_database where datname = current_database();`

### 16. Encerrar: snippets, ata e descarte do backup
1. Apague no Studio as consultas salvas usadas nos passos 5, 7, 8, 13 e 15 (menu do snippet > Delete).
2. Feche a ata: modo, números do ensaio e da execução, resultado do Storage, Looker e n8n feitos, lacre gravado.
3. Na data marcada (passo 2), **descarte o backup cifrado** e registre o descarte na ata.

### Como desfazer o lacre (só se precisar limpar de novo antes do lançamento)
Decisão consciente do dono do banco, só se ainda **não houver nenhum dado real**. No SQL Editor:

```
comment on database postgres is 'default administrative connection database';
```

Depois recomece pelo passo 1.

## Se der erro
- O SQL é uma transação única: ou apaga tudo, ou nada. Copie a mensagem inteira e envie para quem mantém o sistema. As mensagens trazem só contagens, nunca dados pessoais.
- `RECUSADO ... LACRADO` (LD002): o banco está lacrado, não rode.
- `RECUSADO ... v_confirmacao` (LD003): a frase não está exata ou não bate com os parâmetros (veja a tabela do passo 8).
- `RECUSADO ... parametro nulo` (LD003): algum parâmetro ficou `NULL`; volte ao valor original.
- `RECUSADO ... v_confere_total` (LD007): o número não bate com o total atual. Refaça o ensaio e copie o número novo.
- `RECUSADO ... comentario proprio` (LD006): o banco tem um comentário que o lacre não sobrescreve (ou é o banco de testes). Use `v_lacrar := false` e avise.
- `RECUSADO: nao ha nenhum admin ativo` (LD008): cadastre ou reative um admin antes. Não continue sem isso.
- `RECUSADO: linhas que ficam apontam para contas que seriam apagadas` (LD009): no modo B, algo que **fica** aponta para uma conta de teste que seria apagada. A mensagem diz onde (só contagens). Causas e remédio:
  - `auditoria`: você manteve a auditoria. Volte `v_apagar_auditoria := true` (frase com ` E AUDITORIA E USUARIOS`).
  - `saudacoes.criado_por` / `decidido_por`: a saudação foi criada ou decidida por uma conta de teste.
  - `perfil_fotos.criada_por` / `removida_por`: a foto de um admin que fica foi trocada ou removida por uma conta de teste.
  - Para saudações e fotos: reative como admin a conta citada antes da limpeza, ou use o **modo A**.
  - Depois do remédio, refaça o ensaio (o número muda).
- `SEM PERMISSAO` / `ESTRUTURA INESPERADA` (LD004): falta migration (passo 3), o usuário não é dono das tabelas, existe tabela que o script não conhece, ou existe tabela/cópia guardada em `bi` ou `privado` (ou view materializada em `public`). Também aparece se o próprio script estiver inconsistente (listas internas de tamanhos diferentes ou fora de ordem): nesse caso o arquivo foi editado errado; baixe de novo do repositório. Não force.
- `VERIFICACAO FALHOU` (LD005): o script percebeu algo estranho (gatilhos, contagens) e desfez tudo.
- `lock timeout`: alguém estava usando o sistema, ou caiu na janela das tarefas automáticas (00:10 a 00:50). Pare o backend, espere e tente de novo.
- Storage `RECUSADO ... Nada foi apagado.`: leia o motivo. Pode ser frase errada, banco lacrado, lacre não conferido (falta a migration `20261129120000`, passo 3), variáveis do backend ausentes, **banco ainda com requisições ou fotos de checklist** (rode antes o SQL, passo 8) ou, no modo B, **contas que não são admin ativo** (rode o SQL no modo B ou use o modo A).
- Storage `FALHA ...` ou `ATENÇÃO: N arquivo(s) do plano não foram apagados`: pode ter apagado uma parte. O que já foi apagado não volta. Rode o **ensaio** (passo 10), confira os números e só então execute de novo; ele só apaga o que ainda sobrou do plano.
