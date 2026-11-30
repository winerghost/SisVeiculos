# Propostas de layout 85 a 97 (aguardando aprovação)

Gere cada imagem no Claude: cole o texto BASE e depois o pedido da tela, anexando os mockups citados. Salve em `docs/mockups/`. Nenhuma tela será criada antes da aprovação. Referências: `docs/plano-acompanhamento-comunicacao-avaliacao.md`.

**BASE (cole antes de cada pedido):** "Mockup de celular 390×844 px, escala 2x, pt-BR, do sistema Controle de Veículos da AGU. Fonte Inter; fundo #F4F6F9, cartões brancos com borda #DDE3EC, texto #0E1B2E, secundário #55627A, primária #0F3D75, foco #1A5FB4, erro #B3261E; raio 8 px em campos e botões, borda de campo #8493AB, alvos de 44 px ou mais. Cabeçalho com voltar, título e sino. Siga as imagens anexas 12, 15 e 83. Dados fictícios. Só o que está descrito, sem recursos extras. Pedido:"

**85 · Detalhe com chegada prevista** (`/requisicoes/detalhe`, `/motorista/detalhe`)
```
| Veículo 01                 (Em uso) |
| Sede -> Fórum Federal               |
| Saída registrada: 28/11 às 14:40    |
| Chegada prevista: 15:02 · Atrasada  |
```
Vazio: linha ausente. Erro: o alerta do detalhe. Pedido: "Detalhe em uso com a linha 'Chegada prevista ao destino: 28/11/2026 às 15:02'. Faça duas variantes lado a lado: 'No prazo' em verde e 'Atrasada' em vermelho, sempre com texto e legenda 'Estimativa pela rota'."

**86 · Avaliar viagem** (cartão no detalhe concluído, solicitante)
```
| Avalie a viagem e o veículo         |
| [1] [2] [3] [4] [5]  ruim -> ótimo  |
| Comentário (opcional) [........]    |
| Não cite nomes.   [Enviar avaliação]|
```
Vazio (sem direito ou prazo vencido): cartão ausente. Erro: alerta da API, texto preservado. Após enviar: "Avaliação enviada" só leitura. Pedido: "Cartão 'Avalie a viagem e o veículo' com cinco botões de nota de 1 a 5 (4 selecionado), campo de comentário com 'Até 300 caracteres. Não cite nomes de pessoas.', prazo 'Disponível até 05/12/2026' e o botão 'Enviar avaliação'. Variantes: enviando, erro da API e já enviada."

**87 · Avaliação vista pela equipe** (detalhe, autorizador/admin)
```
| Avaliação da viagem                 |
| 4 de 5 · 29/11/2026 às 09:10        |
| "Veículo limpo, ar com ruído."      |
```
Vazio: "Ainda não avaliada". Erro: alerta. Pedido: "Seção 'Avaliação da viagem' no detalhe concluído: nota '4 de 5', data e comentário. Variantes: só nota, 'Ainda não avaliada'."

**88 · Dashboards › Avaliações**
```
| [Média 4,3] [Avaliações 18]         |
| Média por mês   (barras)            |
| Por veículo     (barras)            |
| Ver como tabela                     |
```
Vazio: "Sem dados no período."; grupo pequeno: "menos de 5 avaliações". Erro: alerta. Pedido: "Painel no padrão da imagem 51, com cartões 'Média' e 'Avaliações', gráfico por mês, barras por veículo, 'Ver como tabela' e sem comentários. Variantes: vazio e 'menos de 5 avaliações'."

**89 · Mensagens (aberta)** (`/requisicoes/mensagens`)
```
| < Mensagens          Sede -> Fórum  |
|      Equipe 14:20: Confirme o local |
| Você 14:22: Portaria principal      |
| [Escreva uma mensagem...........]   |
| 0/500                      [Enviar] |
```
Vazio: "Nenhuma mensagem ainda." Erro ao enviar: alerta acima do campo, texto mantido. Carregando: spinner. Pedido: "Tela de mensagens: bolhas do outro à esquerda (branca) e próprias à direita (#DCEBFF), autor e hora, marcador 'Novas', campo fixo no rodapé com contador 0/500 e 'Enviar', aviso 'Não informe dados pessoais desnecessários.' Variantes: vazia, erro ao enviar, teclado aberto. Inclua o cartão 'Mensagens · 2 novas' do detalhe."

**90 · Mensagens: só leitura e ocultar (admin)**
```
| (i) Requisição encerrada: só leitura|
| Equipe 14:20: Confirme o local [...]|
| -- Mensagem ocultada pelo admin --  |
| Diálogo: Ocultar? [Voltar][Ocultar] |
```
Vazio: "Nenhuma mensagem foi trocada." Erro: alerta no diálogo. Pedido: "Mensagens em modo só leitura, sem campo, com uma mensagem ocultada, e o diálogo 'Ocultar esta mensagem? O texto deixa de ser exibido e a ação é registrada.' com 'Voltar' e 'Ocultar' (contorno #8A1F17)."

**91 · Aviso e aceite de localização** (motorista)
```
| Compartilhar sua localização        |
| • O quê / quem vê / por quanto tempo|
| • Só com o app aberto e tela acesa  |
| [TEXTO DO TERMO - definir com a AGU]|
| [Aceitar]   [Agora não]             |
```
Vazio (termo indisponível): "Não foi possível carregar o termo" e "Tentar novamente", sem aceitar. Erro ao gravar: alerta, nada é enviado. Variante "O termo mudou". Pedido: "Tela cheia com ícone de localização e blocos curtos: posição durante a viagem em uso; vista por autorizador e administrador; apagada após 30 dias; só com o app aberto em primeiro plano; o celular pode pedir permissão de novo; pode parar quando quiser. Área '[texto do termo a definir pela AGU]', versão e botões 'Aceitar' e 'Agora não' de mesmo tamanho. Variantes: termo novo e erro."

**92 · Indicador fixo** (motorista, todas as telas)
```
|(•) Compartilhando localização [Parar]|
|  < Viagem                           |
| Em uso ... [Registrar chegada agora]|
```
Estados: aguardando, sem conexão, pausado ("Retomar"). Nenhuma viagem: barra ausente. Pedido: "Barra fixa no topo do detalhe do motorista em uso, com ponto verde, 'Compartilhando localização' e botão 'Parar' de 44 px. Variantes: 'Aguardando localização', 'Sem conexão: envio parado' e 'Envio pausado' com 'Retomar'."

**93 · Permissão negada** (motorista)
```
| (!) Localização bloqueada no celular|
| 1. Abra as configurações do site    |
| 2. Permita Localização  3. Volte    |
| [Tentar novamente]                  |
```
Variantes: sem suporte; GPS indisponível. Pedido: "Cartão de alerta como a imagem 66 com passos para Android (Chrome) e iPhone (Safari), 'A viagem continua normalmente.' e 'Tentar novamente'. Variante: aparelho sem suporte."

**94 · Segurança › Compartilhamento de localização**
```
| Compartilhamento de localização     |
| Aceito em 28/11/2026 · versão 1     |
| [Revogar aceite]                    |
```
Vazio: "Você ainda não aceitou." Erro: alerta. Pedido: "Seção na tela Segurança (imagem 35) com data e versão do aceite, link 'Ler o termo' e 'Revogar aceite' (contorno #8A1F17), mais o diálogo 'Revogar o aceite? O envio para agora e a próxima viagem pedirá de novo.' Variantes: sem aceite e revogado."

**95 · Acompanhar ao vivo** (autorizador/admin, detalhe em uso)
```
| Trajeto no mapa                     |
| [ mapa: rota + (carro)            ] |
| Atualizado há 12 s · precisão ±15 m |
| [Acompanhar] -> [Parar de acompanhar]|
```
Carregando: "Buscando posição..." Pedido: "Variante da imagem 83 com status 'Em uso': rota, marcador do veículo com círculo de precisão, 'Atualizado há 12 s', botão 'Centralizar' de 44 px, atribuição do mapa e aviso 'A consulta é registrada.' Inclua o estado antes de tocar em 'Acompanhar'."

**96 · Acompanhar: sem sinal, sem posição, erro**
```
| [ mapa: marcador cinza            ] |
| Sem sinal · última posição há 4 min |
| (ou) Nenhuma posição recebida ainda |
```
Pausado, sem aceite e falha de conexão viram texto neutro vindo da API (não expor recusa do motorista: Q4). Sem WebGL: cartão de texto. Pedido: "Três variantes da 95: 'Sem sinal · última posição há 4 min' com marcador cinza; 'Nenhuma posição recebida ainda' sem marcador; erro de conexão com 'Tentar novamente'. Mais uma sem mapa, só texto."

**97 · Configurações: quatro recursos**
```
| Chegada prevista            ( o  )  |
| Avaliação da viagem         ( o  )  |
| Mensagens na requisição     ( o  )  |
| Acompanhamento ao vivo      ( o  )  |
| Exige: Trajeto no mapa, Motorista   |
```
Vazio: não se aplica. Erro: alerta da API (dependência) e interruptor volta. Pedido: "Configurações como a imagem 84 com os quatro interruptores desligados e uma linha de descrição cada; 'Chegada prevista' e 'Acompanhamento ao vivo' desabilitados com 'Exige Trajeto no mapa' e 'Exige Trajeto no mapa e Motorista'. Sem selo 'Novo'."

