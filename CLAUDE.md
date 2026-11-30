# CLAUDE.md — Controle de Saída e Chegada de Veículos (AGU)

Sistema PWA para agendar, autorizar e registrar saída/chegada de veículos da AGU.
Dados de servidores e deslocamentos oficiais: tratar como sensíveis (LGPD). Idioma da UI e das respostas: pt-BR.

## Regra de ouro: o backend manda, o frontend só exibe
- Toda regra de negócio e toda validação (campos, permissões, estados, conflito de horário) vivem apenas no backend (Flask) e no banco.
- O frontend exibe dados e envia a intenção do usuário. Sem cálculo de disponibilidade, checagem de permissão ou validação de regra no cliente.
- No cliente só atributos HTML nativos de UX (`required`, `type`). A API sempre revalida; o front mostra a mensagem de erro recebida.
- Botões e ações aparecem conforme o que a API devolve (ex.: `acoes_permitidas` na resposta), nunca por role calculada no cliente.

## Stack
- Frontend: Next.js (App Router) + TypeScript + shadcn/ui (Tailwind), `output: 'export'` servido por nginx-alpine. Apenas client components (sem SSR, route handlers ou Server Actions).
- Backend: Python 3.12 + Flask (factory + blueprints sob `/api`; regra de negócio em `services/`, nunca nas rotas).
- Banco/Auth: Supabase hospedado (Postgres + Auth). O front usa o SDK só para login; os dados passam pelo Flask.
- Automação: n8n externo via webhook (só notifica e agrega; nunca decide autorização). Webhook autenticado por token, chamado de forma assíncrona pelo backend. Infra: Docker com imagens Alpine. CI: GitHub Actions.
- Webhook n8n: saída e chegada enviam TODOS os dados (linha inteira da requisição e do veículo via `select *`, nomes, km, localização e checklist sem fotos), por decisão expressa do dono do projeto: os filtros são feitos no n8n. Os demais eventos seguem mínimos. Ficam fora só segredos e acessos (denylist: token, senha, URL/caminho de Storage, e-mail, CPF, telefone/celular) e os campos de recurso desligado; e-mail e telefone só saem pelo bloco `contatos` e pelas pessoas de saída/chegada. Exceções aprovadas (2026-11-15): o telefone (WhatsApp, `perfis.telefone`, só o admin cadastra) e o e-mail de login (`auth.users`, lido pelo backend via Admin API; conta inativa também envia) vão em todos os eventos de requisição no bloco `contatos` (solicitante, autorizador e motorista se o recurso estiver ligado) e nas pessoas de saída/chegada (montados à parte, fora da denylist; e-mail ou telefone em outra coluna segue barrado); nunca em log nem em outra rota que não seja admin. Exceção aprovada (2026-11-15): bloco `resumo` (nome do solicitante, saída prevista `hora_saida`/`hora_saida_fmt` e trajeto; nunca `observacao`) em todos os eventos de requisição, montado à parte por allowlist; ausente em `checklist.registrado`. Aprovado (2026-11-16), sem dado pessoal e por allowlist por evento: `requisicao.cancelada` leva `cancelamento` (`origem` equipe/solicitante, `status_anterior`) e a designação, troca ou remoção de motorista após a autorização gera `requisicao.motorista_alterado` com `motorista_alteracao` (`tipo`, `status`); o motorista novo sai só em `contatos` e o anterior nunca sai. Exceção aprovada (2026-11-27): o motivo informado ao negar ou cancelar (`requisicoes.motivo`, texto livre que pode conter dado pessoal) vai em `cancelamento.motivo` (`requisicao.cancelada`) e em `negacao.motivo` (`requisicao.negada`), por allowlist; nos demais eventos não há bloco de motivo (saída/chegada seguem com a linha inteira) e ele nunca vai a log. Exceção aprovada (2026-11-29): do trajeto no mapa, saída e chegada levam em `trajeto_mapa`, por allowlist, só os rótulos de origem e destino, distância, duração e provedor; coordenadas e geometria nunca vão ao n8n.
- REGRA PERMANENTE: toda informação nova que surgir no desenvolvimento (coluna, tabela, recurso ou dado ligado à requisição, ao veículo, ao checklist, ao km, à localização, ao motorista etc.) DEVE chegar ao webhook em saída e chegada. Coluna nova em `requisicoes` ou `veiculos` já passa sozinha; tabela ou recurso novo exige incluir no `_detalhes_webhook`. Atualizar o teste de regressão do webhook na mesma mudança.
- Recebimento no n8n (workflow SisVeiculo): Webhook com Raw Body e nó Code "Verificar assinatura" (Bearer, HMAC sobre `<X-Timestamp>.<corpo bruto>`, janela de 300 s, dedup por `X-Evento-Id`). Mudou o formato da assinatura ou dos cabeçalhos: atualizar esse nó junto.
- Trade-offs: Front→Flask→Supabase centraliza regras e secrets ao custo de um serviço a mais. Conflito de horário no banco (exclusion constraint) é seguro contra concorrência, mas exige `btree_gist`. Export estático é leve e compatível com Capacitor, mas `NEXT_PUBLIC_*` fica embutido no build.

## Contas e perfis (role vem de `perfis` no banco, nunca do cliente)
- Dois tipos de conta, usuário e administrador, ambas no Supabase Auth com linha em `perfis` (nome, unidade, role, ativo).
- `solicitante` (conta de usuário): cria requisição; vê e cancela as próprias enquanto `solicitada`.
- `autorizador` (usuário da UEA no grupo autorizador): aprova/nega, registra saída e chegada, vê tudo.
- `admin` (conta de administrador): gerencia usuários, grupos, veículos e Configurações. Toda ação administrativa vai para `auditoria`.
- Sem autocadastro: o admin cria ou convida a conta por e-mail, institucional ou Gmail (convite de uso único, com prazo de validade). O primeiro admin nasce por seed/migration, nunca por endpoint público.
- O backend impede o admin de rebaixar ou desativar a si mesmo e garante sempre ao menos um admin ativo.
- Conta inativa não faz login e mantém o histórico (nunca apagar). Senha e redefinição pelo fluxo do Supabase.

## Requisição
- `usuario_logado` vem do JWT no servidor, nunca do body. `nome_solicitante`, `unidade` (PU, PF, CJU, UEA), `hora_saida`, `trajeto` obrigatórios.
- `hora_saida` é a saída **prevista**. A saída e a chegada reais ficam em colunas da própria requisição: `saida_real_em`, `chegada_real_em` (nulas até ocorrerem), `saida_registrada_por`, `chegada_registrada_por`. O autorizador registra ambas.
- `observacao` opcional e limitada; `veiculo_id`; `autorizado_por`, `autorizado_em`. Placa fica em `veiculos`; km e motorista só via recurso opcional.
- `status`: solicitada → autorizada → em_uso → concluida; também negada e cancelada. CHECK `chegada_real_em > saida_real_em`; `em_uso` exige saída real e chegada nula; `concluida` exige as duas. Sem DELETE físico. Sem prazo máximo nem antecedência mínima na v1.
- `hora_saida` não pode ser anterior ao horário atual do servidor (tolerância de 10 min, fuso America/Sao_Paulo); só vale na criação (autorizar, saída e chegada não revalidam). O seletor abre na sugestão do servidor (`GET /api/requisicoes/horario-referencia`, agora arredondado para cima de 5 em 5 min); o calendário não desabilita dias, quem recusa é a API.
- Cor da data e hora: a API devolve `situacao_horario` (`no_prazo` verde, `proximo` amarelo quando faltam 10 min ou menos, `atrasado` vermelho após o horário; `null` fora de solicitada/autorizada). O front só mapeia para a cor, com texto sempre legível.

## Regra central: veículo ocupado
Só abre requisição se o veículo estiver livre. Decisão: uma requisição aberta por veículo (sem reserva futura, funciona como fila). O veículo só aceita novo pedido após a conclusão, negativa ou cancelamento da anterior.
- Índice único parcial em `veiculo_id` para status abertos (solicitada, autorizada, em_uso). Sem `hora_chegada_prevista`. Negada, cancelada e concluida liberam o veículo.
- A API traduz o erro do banco em mensagem clara. A UI só exibe a disponibilidade informada pela API.
- Teste de concorrência obrigatório: duas requisições simultâneas, só uma persiste.

## Recursos opcionais (menu de Configurações)
- Desligados por padrão: só funcionam se o `admin` os habilitar em Configurações. Estado na tabela `configuracoes`; cada alteração vai para `auditoria`.
- O backend é a fonte da verdade: com o recurso desligado, a API ignora os campos e recusa os endpoints. O frontend só exibe o que a API informar como habilitado.
- Quilometragem: ligada, km de saída e de chegada são obrigatórios e o km de chegada não pode ser menor que o de saída.
- Abastecimento e manutenção: ligado, registra abastecimentos e manutenções por veículo, com alerta de revisão por km (exige Quilometragem ligada).
- Checklist: ligado, é obrigatório na saída e na chegada (avarias, combustível, fotos). Fotos em Storage privado do Supabase com URL assinada.
- MFA: ligado, o login de `admin` e `autorizador` exige segundo fator (TOTP do Supabase Auth); a verificação é feita no backend. `solicitante` segue só com senha. Desligado, vale só senha para todos.
- Notificações push (Web Push, sem Capacitor): ligado, o backend envia avisos genéricos (sem dados da requisição) aos aparelhos inscritos; exige chaves VAPID no servidor, HTTPS e, no iOS/iPadOS 16.4+, o PWA na tela inicial. Os destinatários vêm das notificações internas (regras do banco); não depende do n8n. Novos tipos de notificação não podem levar dados pessoais ao push.
- Passkeys (WebAuthn, 1ª etapa): ligado, o usuário cadastra passkeys e as usa para reautenticação; o Supabase Auth segue como único emissor de JWT e o login por senha não muda; a verificação criptográfica é do Flask; exige HTTPS e WEBAUTHN_* no servidor.
- Compartilhar requisição como imagem: ligado, a API inclui `compartilhar_imagem` em `acoes_permitidas` (grupo `consultar`) para quem já pode ver a requisição (não muda quem vê) e o detalhe oferece compartilhar/baixar um PNG; "Copiar link" (exige login) existe sempre. Exceção LGPD aprovada (2026-11-17): a imagem é gerada no próprio aparelho só com os dados já devolvidos pela API, sem fotos, e-mail, telefone, checklist nem localização; a observação só entra se o usuário marcar. Fica fora da exportação/importação de dados.
- Trajeto no mapa: ligado, o cliente envia só origem e destino; o backend consulta o provedor (OpenRouteService, chave só no servidor), recalcula a rota e gera o texto `trajeto`; a origem é gravada só como rua, bairro e cidade, sem número, com coordenadas aproximadas (3 casas decimais); com o provedor indisponível vale o texto digitado. Quem vê o texto do trajeto pode ver o mapa; coordenadas e geometria não vão a calendário, imagem, IA, relatórios, push, logs nem n8n. A origem vem de uma leitura única da posição do aparelho (editável) e o mapa de fundo é carregado pelo navegador do OpenFreeMap, que recebe o IP e a área vista (CSP só `https://tiles.openfreemap.org`). Fora da exportação/importação; ligar só após aprovação da AGU. Ver `docs/trajeto-mapa.md`. Exceção LGPD aprovada (2026-11-29): no detalhe, quem pode ver o mapa tem o link "Abrir no Google Maps", que só ao toque envia ao Google as coordenadas do destino (nunca origem, rótulos, nome ou id); sem chave, SDK ou mudança de CSP, e o mapa na tela segue o atual.
- Chegada prevista (exige Trajeto no mapa): a API informa na leitura a chegada **ao destino** (saída real, ou a prevista antes dela, mais a duração da rota) em requisições autorizadas e em uso, e a envia ao n8n em saída e chegada. É só informativa: nada é gravado, não há situação de atraso e o veículo só é liberado no registro da chegada, na volta. Fora da exportação/importação.
- Avaliação da viagem: ligado, só o solicitante avalia a requisição concluída, uma vez, em até 7 dias (nota 1 a 5 e comentário opcional de até 300 caracteres), append-only. Autorizador e admin veem no detalhe; o motorista da viagem nunca; média agregada só com 5 avaliações ou mais. Exceção à REGRA PERMANENTE do webhook (dono, 2026-11-29): nota e comentário nunca vão ao n8n; o comentário também não vai a IA, relatórios, calendário, push nem logs. Comentário apagado após 12 meses (a nota fica). Fora da exportação/importação. Ver `docs/avaliacao-viagem.md`.
- Mensagens na requisição: ligado, solicitante, autorizador, admin e o motorista designado atual (desde a designação) trocam texto de até 500 caracteres com a requisição aberta; vigilante fora; sem editar nem apagar, o admin só oculta; quem não é equipe vê "Equipe". Exceção à REGRA PERMANENTE do webhook: mensagens nunca vão ao n8n; o texto também não vai a push, e-mail, IA, relatórios, calendário, auditoria nem logs. Guardadas 12 meses (exceção autorizada pelo dono ao "sem DELETE físico", só pelo expurgo). Fora da exportação/importação. Ver `docs/comunicacao-requisicao.md`.
- Desligar um recurso nunca apaga dados já gravados.

## Banco
- Migrations em `supabase/migrations/`. Tabelas: `perfis`, `veiculos`, `requisicoes`, `auditoria` (append-only, toda transição gera linha).
- RLS ativo em todas as tabelas (deny-by-default), mesmo usando `service_role` no Flask. `timestamptz` sempre, fuso fixo documentado.

## Segurança (inegociável)
- Nunca commitar segredos. `service_role` só no backend; no front, apenas URL e `anon key`. gitleaks no CI.
- Validar JWT (assinatura, exp, aud, iss) em toda rota protegida; checar role no servidor; filtrar por dono (anti-IDOR).
- CORS restrito, rate limit em login e criação, CSP no nginx do frontend e HSTS no Cloudflare, IP real do cliente via `CF-Connecting-IP`, payload limitado, SQL parametrizado, saída sanitizada.
- LGPD: coletar o mínimo, sem dados pessoais em logs, n8n ou IA sem aprovação (exceções aprovadas: saída/chegada no n8n com todos os dados, telefone e e-mail no bloco `contatos` e o bloco `resumo` (nome do solicitante, saída prevista e trajeto) de todo evento de requisição, ver Stack). Confirmar a política de segurança da AGU antes de produção.
- `pip-audit`, `npm audit`, Trivy; containers não-root, read-only e com versões fixadas. Alpine por padrão; usar `slim` só se uma dependência falhar em musl, informando o motivo.

## PWA e visual
- Visual: shadcn/ui com tokens da AGU (primária `#0F3D75`, foco `#1A5FB4`, erro `#B3261E`, fonte Inter). Raio 8px, alvos de toque ≥ 44px e borda de campo `#8493AB` (contraste ≥ 3:1, mais escura que o padrão do shadcn). Data e hora: `Drawer` com `Calendar` em pt-BR e seletores de hora e minuto; o servidor valida.
- Movimento (padrão do sistema): CSS puro, sem biblioteca de animação; sutil (< 0,6 s por elemento, splash ~1,8 s uma vez por sessão), um gesto por elemento. Toda tela nova usa as classes de `globals.css`: `pagina-entra` (entrada de página, já no `AppShell`), `lista-animada` (cascata em listas), `abertura-item`/`abertura-logo` (abertura) e `saudacao-*`. Tudo respeita `prefers-reduced-motion` (regra global zera duração e atraso) e nunca esconde conteúdo essencial nem atrasa ação. Animação é só visual: nenhuma regra de negócio depende dela.
- Manifest (`display: standalone`, ícones 192/512 maskable) e service worker: cache-first para assets, network-first para API.
- Sem escrita offline na v1; não cachear dados autenticados de forma persistente. HTTPS obrigatório. Mobile-first, toque ≥ 44px, WCAG/eMAG.

## Deploy (VPS Hostinger)
- No servidor só se roda `git pull` e `docker compose`. Nunca editar arquivos na VPS. O `.env` fica fora do git (criado uma vez a partir de `.env.example`).
- Fluxo: Cloudflare (SSL Full strict) → proxy reverso do CloudPanel → `127.0.0.1:8080` (frontend nginx, que encaminha `/api` ao backend gunicorn). Só o frontend publica porta, e apenas em 127.0.0.1. O n8n não roda nesta stack: o backend só chama webhooks dele.
- O código vai dentro da imagem (sem bind mount). Ao final de cada alteração, informe explicitamente se o servidor precisa de `--build`, decidindo com `git diff --name-only`:
  - `docker compose up -d --build`: mudou `backend/`, `frontend/`, Dockerfile, `requirements.txt`, `package*.json`, `next.config.*`, `SUPABASE_URL` ou `SUPABASE_ANON_KEY`.
  - `docker compose up -d` (sem build): mudou só `.env` do backend ou o `docker-compose.yml`.
  - Migrations: `supabase db push` pelo pipeline, nunca pelo servidor. Mudanças em `nginx.conf` ou `security-headers.conf` já contam como `frontend/` (exigem `--build`).
- Limpeza pré-lançamento (SQL + Storage, ensaio por padrão, lacre): só pelo runbook `docs/limpeza-pre-lancamento.md`.
- Comandos git de leitura (`git diff`, `git status`, `git log`) são livres. Commit e push só quando o usuário pedir.

## Convenções e testes
- Python: type hints, ruff + black, erros em `{"erro": {"codigo", "mensagem"}}`. TS estrito, ESLint + Prettier. Conventional Commits.
- pytest: máquina de estados, permissões, IDOR, sobreposição, concorrência. Playwright: login → solicitar → autorizar → saída → chegada.

## Pontos em aberto (perguntar, não presumir)
- Hoje há um só veículo, mas mantenha a tabela `veiculos` e o `veiculo_id` (o admin cadastra mais no futuro). `hora_saida` é prevista, com saída real registrada à parte?
- Quem registra a chegada? Prazo máximo de uso e antecedência mínima?
- Login por SSO gov.br em vez de e-mail e senha? Campos extras (motorista, placa, km)?

## Como trabalhar
1. Apresente alternativas com trade-offs antes de decisões não triviais e aguarde confirmação.
2. Ordem: migrations + RLS + constraint → auth JWT → CRUD e estados → UI → PWA → n8n → CI/CD → hardening.
3. Mudanças pequenas; rode lint e testes antes de concluir. Nunca desabilite RLS ou validações para "fazer funcionar".
4. Nunca imprima ou commite segredos; se achar um, avise de imediato.
5. Fora do escopo v1: offline com escrita, app em loja e GPS.
6. Antes de criar qualquer tela, consulte `docs/mockups/` (imagens e README) e siga o layout. Os mockups são referência visual, não fonte de regras: em conflito, vale este arquivo.
