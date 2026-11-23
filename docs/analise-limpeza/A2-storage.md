# A2: Limpeza do Storage (análise, sem alteração de código)

Data: 2026-11-23. Escopo: `backend/app/ops/limpar_storage.py`, `backend/tests/test_ops_limpar_storage.py`, adaptadores de Storage (`backend/app/repositorios/armazenamento.py`, `armazenamento_avatares.py`), migrations de bucket e as posteriores a `20261129120000`, e dados que ficam fora do banco.
Referências: `CLAUDE.md` e `docs/limpeza-pre-lancamento.md`.

## Resumo

- **Buckets existentes nas migrations:** só `checklists` (`20261107122100_checklist_storage.sql:37`) e `avatares` (`20261107122420_perfil_foto_storage.sql:27`). Nenhuma migration posterior a `20261129` cria bucket ou tabela em `public`: as `202612*` só alteram o que já existe, e as BI (`20261121235930`… `20261123143344`, ainda não rastreadas no git) criam o schema `bi` com views e o papel `looker_reader`. A classificação das 21 tabelas do SQL e os dois buckets do script continuam completos.
- **Prefixos cobertos:** `checklists/<req>/<momento>/<id>.<ext>` (apaga tudo); `avatares/<uid>/<id>.<ext>` (final) e `avatares/tmp/<uid>/<id>` (staging). Todos estão cobertos pelo `dono_do_caminho` e pela regra "vigente fica".
- **Lacre:** a RPC `ops_banco_lacrado` só devolve booleano, é `SECURITY DEFINER` com `search_path` vazio e só `service_role` executa. O script falha fechado (sem lacre confirmado, recusa a execução) e a saída é segura (só contagens). Isso está correto e testado.
- **Ponto principal:** o script **não confere** se o SQL rodou antes nem se rodou no mesmo modo. A ordem "SQL primeiro, Storage depois" e o "mesmo modo" dependem só do operador. É daí que vêm os dois achados Altos.

Achados: 2 Altos, 4 Médios, 6 Baixos. Nenhum crítico.

---

## Alto

### A-1. Modo B no Storage depois do SQL no modo A apaga a foto atual de pessoas reais
- **Onde:** `backend/app/ops/limpar_storage.py:165-170` (filtro `apagar_usuarios and dono_do_caminho(c) not in admins`); `rodar` em `:243-248` não confere o estado do banco.
- **Problema:** no modo A as contas mantidas **são as pessoas reais** (`docs/limpeza-pre-lancamento.md:25`). Se o operador rodar `--executar --apagar-usuarios` por engano (o modo do SQL fica num snippet do Studio e o do Storage num comando separado), o script apaga a foto **vigente** de todo não-admin. A linha em `perfil_fotos` continua com `removida_em IS NULL` e aponta para um arquivo que não existe mais: avatar quebrado e sem volta pelo script. Se não houver nenhum admin ativo, `admins` fica vazio e todas as fotos são apagadas. Nesse caso o SQL recusaria (LD008), mas o Storage não recusa.
- **Correção proposta:** antes de planejar no modo `--apagar-usuarios`, ler `perfis` e **recusar** (`Recusado`, saída 2) se:
  1. não houver admin ativo (espelha o LD008); ou
  2. existir algum perfil que não seja admin ativo. Isso prova que o SQL do modo B ainda não rodou ou que rodou no modo A. Mensagem: "o banco ainda tem contas que não são admin ativo: rode antes o SQL no modo B (v_manter_usuarios = false) ou use o modo A".
  
  Incluir `FonteBanco.contagem_perfis_nao_admin()` e testes para os dois casos.

### A-2. `checklists` é esvaziado sem conferir se o banco já foi limpo
- **Onde:** `backend/app/ops/limpar_storage.py:159-160`; doc `:59` ("sempre esvaziado") e `:154`.
- **Problema:** o bucket é apagado por inteiro, sem olhar `checklist_fotos`. Há três cenários comuns em que isso dá errado:
  - O operador roda só o **ensaio** do SQL. O ensaio termina com erro de propósito, e é fácil confundir com sucesso. Em seguida ele roda o Storage: as fotos somem e as linhas de `checklist_fotos`/`checklists` ficam apontando para o nada.
  - O Storage roda **depois do início do uso real e antes do lacre**. O lacre é opcional e só vem no passo 10. Nesse intervalo, o passo 9 manda "rodar de novo o ensaio do Storage", e a mensagem `Storage FALHA` do doc (`:194`) diz "é seguro rodar de novo". Uma nova execução apagaria fotos de checklist **reais**.
  - O SQL roda num projeto e o Storage em outro: o ref vem do `SUPABASE_URL` do container e não é cruzado com o banco.
- **Correção proposta (escolher uma):**
  - (a) **Recusar** a execução se `count(checklist_fotos) > 0` (ou `requisicoes > 0`), com a mensagem "rode antes o SQL de limpeza". É simples, fecha a ordem SQL→Storage e coincide com o doc.
  - (b) Trocar "sempre esvaziado" por "apaga só o que não tem linha em `checklist_fotos`" (mesma lógica de órfão de `avatares`). Fica idempotente e seguro após o lançamento, mas muda a regra documentada.
  
  Recomendo (a) e deixar (b) como reforço. As duas pedem um teste novo. A decisão é do dono, porque muda o comportamento documentado.

---

## Médio

### M-1. Plano velho: fotos enviadas entre o plano e a remoção podem ser apagadas
- **Onde:** `backend/app/ops/limpar_storage.py:248` (plano), `:258-261` (espera a frase pelo stdin, sem limite de tempo), `:272` (remove o plano antigo).
- **Problema:** o backend está **no ar** durante o Storage (doc `:136`). O fluxo de foto de perfil grava o arquivo final e depois a linha em `perfil_fotos`. Se a listagem pegar o arquivo antes da linha existir, ele entra no plano como órfão e é apagado depois que o operador digitar a frase, o que pode levar minutos. Resultado: foto vigente sem arquivo. O mesmo vale para `tmp/` de um envio em curso: o envio falha para o usuário.
- **Correção proposta:** depois da frase e imediatamente antes de `executar_plano`, reler `caminhos_fotos_vigentes()` (e `admins_ativos()`) e tirar do plano o que virou vigente. Para `tmp/`, apagar só staging com mais de N minutos: o `list` traz `created_at`/`updated_at`. Teste: `BancoFalso` que muda os vigentes entre o plano e a execução.

### M-2. A conferência pós-remoção vira "FALHA", e o doc manda repetir
- **Onde:** `backend/app/ops/limpar_storage.py:273-285`; doc `:194`.
- **Problema:** com o sistema no ar, qualquer checklist ou staging novo aparece na conferência como "ainda deveria ter sido apagado". O script sai com 1 e o doc diz que é seguro rodar de novo. Com A-2 sem correção, isso apaga dado real.
- **Correção proposta:** na conferência, contar só os caminhos que estavam **no plano original** e não foram removidos (`set(plano.a_apagar) & set(listar_arquivos(...))`). Itens novos aparecem como informação, sem gerar FALHA. Ajustar o texto do doc `:194` para "rode o **ensaio** e confira antes de executar de novo".

### M-3. n8n guarda os payloads completos dos testes, e a limpeza não trata disso
- **Onde:** fora do repositório (workflow SisVeiculo). Origem: `backend/app/notificacoes/n8n.py:31-33,220,391`; CLAUDE.md (Stack: saída/chegada com **todos** os dados, mais `contatos` com e-mail e telefone).
- **Problema:** o histórico de execuções do n8n (Executions) guarda o corpo bruto de cada evento de teste: nomes, e-mail, telefone, trajeto, km, localização e checklist. A deduplicação por `X-Evento-Id` (staticData ou tabela do nó Code "Verificar assinatura") também acumula ids. Depois da limpeza, isso é a maior cópia de dado pessoal de teste que sobra, e o runbook não menciona.
- **Correção proposta:** acrescentar ao `docs/limpeza-pre-lancamento.md` um passo manual "n8n": apagar as execuções do workflow SisVeiculo até a data da limpeza, zerar o store de dedup (seguro, porque os `evento_id` são uuid4 e não colidem) e conferir a retenção (`EXECUTIONS_DATA_PRUNE`/`MAX_AGE`; a retenção já está pendente na memória do projeto). Avisar também que as mensagens de WhatsApp e os e-mails já enviados não são apagáveis pelo sistema.

### M-4. Looker Studio / `looker_reader` pode ter cache dos dados de teste
- **Onde:** `supabase/migrations/20261121235930_bi_views_e_looker_reader.sql:5-87` e seguintes (não rastreadas).
- **Problema:** as views `bi.*` leem `requisicoes`, então ficam vazias quando o SQL limpa. Mas fontes de dados e extrações do Looker Studio guardam cache, e relatórios exportados ficam fora do banco.
- **Correção proposta:** no runbook, incluir "atualizar ou limpar o cache das fontes do Looker Studio e apagar extrações e exportações de teste". Observação: essas migrations têm timestamp anterior às `202612*` já aplicadas, e `supabase db push` pode exigir `--include-all`. Isso é tarefa do db-supabase.

---

## Baixo

### B-1. A contagem do SQL e a do Storage divergem por causa do placeholder de pasta
- **Onde:** `supabase/ops/limpar_dados_de_teste.sql:372-373` conta todo `storage.objects`; `limpar_storage.py:125` ignora `.emptyFolderPlaceholder` (o teste `:202` confirma que ele fica).
- **Correção:** no SQL, excluir `name like '%/.emptyFolderPlaceholder'` da contagem, ou avisar no doc que os números podem diferir. Para quem não é técnico, número diferente parece erro.

### B-2. O lacre é lido uma vez só
- **Onde:** `limpar_storage.py:235` (lido antes do plano e da espera pela frase).
- **Correção:** reler `banco_lacrado()` logo antes de `executar_plano` (`:272`) e recusar se estiver lacrado ou não puder ser confirmado. É barato e fecha a janela da espera pela frase.

### B-3. Vigentes sem arquivo não aparecem no relatório
- **Onde:** `limpar_storage.py:164-171`.
- **Correção:** informar no relatório quantas fotos vigentes de `perfil_fotos` não têm arquivo (só contagem). Isso ajuda a detectar A-1 ou M-1 depois do fato.

### B-4. Lacunas de teste
- **Onde:** `backend/tests/test_ops_limpar_storage.py`.
- **Faltam testes para:** modo B sem admin ativo (`admins=set()`), que hoje apaga todas as fotos; modo B com perfis não-admin no banco (A-1); checklist com linhas no banco (A-2); vigentes que mudam entre plano e execução (M-1); conferência com arquivo novo (M-2); adaptador `SupabaseClienteStorage` (`:292-315`: `list_buckets` como objeto e como dict, opções `limit/offset/sortBy` repassadas, `remove` em lote); `main()` sem `SUPABASE_URL`/`SUPABASE_SERVICE_ROLE_KEY` (`:367-373`).

### B-5. Push e passkeys continuam fora do banco
- **Onde:** `push_inscricoes` e `credenciais_webauthn` (doc `:28`).
- **Problema:** no modo B, as inscrições de push continuam válidas no serviço de push do navegador (não há mais envio, então é inofensivo), e as passkeys ficam "órfãs" nos aparelhos dos testadores. No modo A, aparelhos de teste que não são da pessoa real seguem inscritos e recebem avisos genéricos (sem dado da requisição).
- **Correção:** no runbook, orientar o modo A a revisar ou remover pelo admin as inscrições de aparelhos de teste, e avisar que o testador pode apagar a passkey "SisVeiculos" do próprio aparelho.

### B-6. Logs e caches em memória
- **Onde:** `docker-compose.yml` (sem `logging:`/`max-size`, driver json-file sem rotação); `frontend/nginx.conf:37-45` (IP e caminho com UUIDs, sem query); `backend/app/extensions.py:76` (rate limit `memory://`); fila em memória do webhook (`n8n.py:315,347`); `resumo_ia` com cache em memória.
- **Problema:** os caches em memória somem com o `stop` do passo 3 (ok). Eventos de webhook ainda na fila nesse momento se perdem, o que é aceitável para teste. Os logs do Docker sobrevivem a `stop/start` e só somem quando o container é recriado. Eles guardam IPs e ids da fase de teste. O service worker não guarda API (`frontend/public/sw.js:13-107`) e o front não persiste cache do TanStack (ok).
- **Correção:** no runbook, depois da limpeza, usar `docker compose up -d --force-recreate` (ou `docker compose rm` + `up`) para descartar os logs antigos. À parte, propor `logging: { driver: json-file, options: { max-size, max-file } }` no compose. Lembrar também os logs do Supabase (API/Auth, retenção do plano) e `auth.audit_log_entries`, que no modo B guarda e-mails de contas apagadas. Esse último é escopo do SQL (A1), mas vale registrar.

---

## Consistência SQL × Storage (conferida)

| Item | SQL | Storage | Situação |
|---|---|---|---|
| Lacre | `like 'sisveiculos:lacrado%'` (`.sql:165`) | `strpos(...) > 0` (migration `:26-28`) | Ok; o Storage é mais restritivo |
| Ensaio lacrado | recusa (LD002) | recusa (`:239-242`) | Ok |
| Admin ativo obrigatório | LD008 (`.sql:330`) | **não confere** | A-1 |
| Mesmo modo | frase muda com o modo (`.sql:170-172`) | frase única `APAGAR ARQUIVOS <ref>` (`:97-98`) | A-1: a frase não diz o modo; sugerir `... E USUARIOS` no modo B |
| Ordem SQL→Storage | só no doc | **não confere** | A-2 |
| Fotos de admin no modo B | `perfil_fotos.usuario_id = any(admins)` | dono pelo caminho `<uid>/` | Ok (o caminho é coluna gerada de `usuario_id`) |
| Bucket desconhecido | só conta | só conta (`:172-173,184`) | Ok |

Sugestão ligada a A-1: no modo B, exigir a frase `APAGAR ARQUIVOS <ref> E USUARIOS`, como no SQL, para que a frase também confirme o modo.
