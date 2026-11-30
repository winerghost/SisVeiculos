"""Implementação do repositório sobre Supabase (PostgREST, service_role).

Todas as consultas usam o cliente PostgREST (parametrizado). A tradução dos erros do
banco (índice parcial de veículo ocupado e SQLSTATE AGxxx) fica aqui.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

import httpx
from postgrest.exceptions import APIError
from supabase import Client

from app.errors import (
    AutoAlteracaoProibida,
    ChecklistForaDaJanela,
    ChecklistObrigatorio,
    Conflito,
    ConviteAbertoExistente,
    ConviteEncerrado,
    ConviteExpirado,
    ConviteInvalido,
    CotaEnvioExcedida,
    DependenciaRecurso,
    DestinatarioInvalido,
    ErroApi,
    ErroInterno,
    FalhaRegistroAcesso,
    NaoEncontrado,
    PlacaDuplicada,
    RecursoDesligado,
    RequisicaoInvalida,
    SemPermissao,
    SistemaOcupado,
    TransicaoInvalida,
    UltimoAdmin,
    VeiculoIndisponivel,
    VeiculoOcupado,
)
from app.modelos import Configuracoes, Perfil, Requisicao
from app.repositorios.cliente_http import criar_cliente_supabase
from app.services.avaliacao import CAMPOS_AVALIACAO
from app.services.avaliacao import MSG_DESLIGADA as MSG_AVALIACAO_DESLIGADA
from app.services.avaliacao import MSG_DUPLICADA as MSG_AVALIACAO_DUPLICADA
from app.services.avaliacao import MSG_NAO_CONCLUIDA as MSG_AVALIACAO_NAO_CONCLUIDA
from app.services.avaliacao import MSG_PRAZO as MSG_AVALIACAO_PRAZO
from app.services.mensagens import CAMPOS_MENSAGEM, MSG_ENCERRADA, MSG_JA_OCULTADA, MSG_REQUISICAO
from app.services.mensagens import MSG_DESLIGADA as MSG_MENSAGENS_DESLIGADAS
from app.services.mensagens import MSG_TEXTO as MSG_MENSAGEM_TEXTO

log = logging.getLogger(__name__)
T = TypeVar("T")

INDICE_VEICULO_ABERTO = "ux_requisicoes_veiculo_aberta"
MSG_DECIDIR_PROPRIA = "Você não pode decidir sobre a sua própria requisição."
MSG_ARQUIVAR_ABERTA = (
    "Só é possível arquivar uma requisição concluída, negada ou cancelada. "
    "Requisições em aberto não podem ser arquivadas."
)

COLUNAS_REQ = (
    "id,usuario_id,nome_solicitante,unidade,hora_saida,trajeto,observacao,veiculo_id,status,"
    "autorizado_por,autorizado_em,saida_real_em,chegada_real_em,saida_registrada_por,"
    "chegada_registrada_por,cancelada_por,cancelada_em,km_saida,km_chegada,km_percorrido,"
    "motorista_id,motorista_alterado_por,motivo,criado_em,atualizado_em"
)

COLUNAS_REQ_SET = frozenset(COLUNAS_REQ.split(","))

MSG_VEICULO_OCUPADO = (
    "Este veículo já possui uma requisição em aberto. "
    "Ele só aceita novo pedido após a conclusão, negativa ou cancelamento da anterior."
)


COLUNAS_CONFIG = (
    "quilometragem,abastecimento_manutencao,checklist,mfa,relatorio_email,relatorio_whatsapp,"
    "notificacao_email_criticos,motorista,motorista_registra,motorista_localizacao,"
    "vigilante_km,autorizador_decide_propria,autorizador_km,motorista_km,notificacao_push,"
    "indicador_conectividade,feedback_tatil,leitor_qr_veiculos,voz_campos,passkeys,"
    "compartilhar_imagem,trajeto_mapa,chegada_prevista,avaliacao_viagem,"
    "comunicacao_requisicao"
)


def rotulo_veiculo(v: dict[str, Any]) -> str:
    placa = v.get("placa")
    return f"{v['descricao']} · {placa}" if placa else str(v["descricao"])


def _expr_dono(
    usuario_id: str | None,
    ou_status: tuple[str, ...] | None,
    ou_registrada_por: str | None = None,
) -> str | None:
    """Com `ou_status` (vigilante): dono OU status na lista, e com `ou_registrada_por`
    também as concluídas em que esse usuário registrou saída ou chegada. Os valores são
    UUID/enum gerados no servidor (nunca texto livre do cliente). None = sem cláusula OR."""
    if usuario_id is None or not ou_status:
        return None
    partes = [f"usuario_id.eq.{usuario_id}", f"status.in.({','.join(ou_status)})"]
    if ou_registrada_por:
        partes.append(
            "and(status.eq.concluida,or("
            f"saida_registrada_por.eq.{ou_registrada_por},"
            f"chegada_registrada_por.eq.{ou_registrada_por}))"
        )
    return ",".join(partes)


def _expr_busca(busca: str | None) -> str | None:
    """`busca` chega NEUTRALIZADA do service (filtros_listagem): sem vírgula, parênteses, aspas,
    barra invertida, dois-pontos, `%` nem `_`; o único curinga é `*`. Por isso não altera a
    estrutura do `or=(...)`."""
    if not busca:
        return None
    return f"nome_solicitante.ilike.*{busca}*,trajeto.ilike.*{busca}*"


def _aplicar_ou(q: Any, *expressoes: str | None) -> Any:
    """Aplica as cláusulas OR em UM único parâmetro `or` (cada uma com 2+ termos). Duas ou
    mais viram `or=(and(or(A),or(B)))`: todas precisam valer, sem depender de como o
    PostgREST combina parâmetros `or` repetidos (a visibilidade nunca é ampliada)."""
    ativas = [e for e in expressoes if e]
    if not ativas:
        return q
    if len(ativas) == 1:
        return q.or_(ativas[0])
    return q.or_("and(" + ",".join(f"or({e})" for e in ativas) + ")")


def _filtros_lista(
    q: Any,
    *,
    usuario_id: str | None,
    status: str | None,
    motorista_id: str | None,
    ou_status: tuple[str, ...] | None,
    ou_registrada_por: str | None,
    busca: str | None = None,
    veiculo_id: str | None = None,
    unidade: str | None = None,
    extra_ou: str | None = None,
) -> Any:
    """Visibilidade (anti-IDOR) + filtros opcionais; compartilhado por listar, contar e
    calendário (`extra_ou`: cláusula OR gerada no servidor, combinada por AND)."""
    if usuario_id is not None and not ou_status:
        q = q.eq("usuario_id", usuario_id)
    q = _aplicar_ou(
        q, _expr_dono(usuario_id, ou_status, ou_registrada_por), _expr_busca(busca), extra_ou
    )
    if motorista_id is not None:
        q = q.eq("motorista_id", motorista_id)
    if status is not None:
        q = q.eq("status", status)
    if veiculo_id is not None:
        q = q.eq("veiculo_id", veiculo_id)
    if unidade is not None:
        q = q.eq("unidade", unidade)
    return q


COLUNAS_CALENDARIO = "id,status,veiculo_id,unidade,hora_saida,saida_real_em,chegada_real_em"
_SET_CALENDARIO = frozenset(COLUNAS_CALENDARIO.split(","))


def _expr_janela_calendario(inicio: str, fim: str) -> str:
    """Intervalo que toca [inicio, fim). `inicio`/`fim` são carimbos UTC gerados no servidor
    (formato AAAA-MM-DDTHH:MM:SSZ, sem vírgula nem parênteses)."""
    return (
        f"and(status.in.(solicitada,autorizada),hora_saida.gte.{inicio},hora_saida.lt.{fim}),"
        f"and(status.eq.em_uso,saida_real_em.lt.{fim}),"
        f"and(status.eq.concluida,saida_real_em.lt.{fim},chegada_real_em.gte.{inicio})"
    )


# RPC `criar_requisicao_com_trajeto` (parâmetros `p_<nome>`) e tabela `requisicoes_trajetos`.
CAMPOS_REQ_RPC = (
    "usuario_id",
    "nome_solicitante",
    "unidade",
    "hora_saida",
    "trajeto",
    "observacao",
    "veiculo_id",
)
CAMPOS_TRAJETO = (
    "origem_rotulo",
    "origem_latitude",
    "origem_longitude",
    "destino_rotulo",
    "destino_latitude",
    "destino_longitude",
    "distancia_m",
    "duracao_s",
    "geometria",
    "provedor",
)
CAMPOS_TRAJETO_RESUMO = (
    "origem_rotulo",
    "destino_rotulo",
    "distancia_m",
    "duracao_s",
    "provedor",
)

TABELA_ARQUIVADAS = "requisicoes_arquivadas"
_COLUNAS_ORDEM = frozenset({"criado_em", "hora_saida", "status"})


def _filtro_arquivadas(q: Any, arquivador_id: str | None, arquivadas: bool | None) -> Any:
    """Arquivamento é por usuário: junção com `requisicoes_arquivadas` restrita às linhas do
    próprio usuário. True = só as arquivadas (inner); False = anti-junção (nenhuma linha dele)."""
    if arquivadas is None or arquivador_id is None:
        return q
    q = q.eq(f"{TABELA_ARQUIVADAS}.usuario_id", arquivador_id)
    return q if arquivadas else q.is_(TABELA_ARQUIVADAS, "null")


def _colunas_arquivadas(base: str, arquivador_id: str | None, arquivadas: bool | None) -> str:
    if arquivadas is None or arquivador_id is None:
        return base
    juncao = "!inner" if arquivadas else ""
    return f"{base},{TABELA_ARQUIVADAS}{juncao}(usuario_id)"


def _configuracoes(r: dict[str, Any]) -> Configuracoes:
    return Configuracoes(
        quilometragem=bool(r["quilometragem"]),
        abastecimento_manutencao=bool(r["abastecimento_manutencao"]),
        checklist=bool(r["checklist"]),
        mfa=bool(r["mfa"]),
        relatorio_email=bool(r.get("relatorio_email")),
        relatorio_whatsapp=bool(r.get("relatorio_whatsapp")),
        notificacao_email_criticos=bool(r.get("notificacao_email_criticos")),
        motorista=bool(r.get("motorista")),
        motorista_registra=bool(r.get("motorista_registra")),
        motorista_localizacao=bool(r.get("motorista_localizacao")),
        vigilante_km=bool(r.get("vigilante_km")),
        autorizador_decide_propria=bool(r.get("autorizador_decide_propria")),
        autorizador_km=bool(r.get("autorizador_km")),
        motorista_km=bool(r.get("motorista_km")),
        notificacao_push=bool(r.get("notificacao_push")),
        indicador_conectividade=bool(r.get("indicador_conectividade")),
        feedback_tatil=bool(r.get("feedback_tatil")),
        leitor_qr_veiculos=bool(r.get("leitor_qr_veiculos")),
        voz_campos=bool(r.get("voz_campos")),
        passkeys=bool(r.get("passkeys")),
        compartilhar_imagem=bool(r.get("compartilhar_imagem")),
        trajeto_mapa=bool(r.get("trajeto_mapa")),
        chegada_prevista=bool(r.get("chegada_prevista")),
        avaliacao_viagem=bool(r.get("avaliacao_viagem")),
        comunicacao_requisicao=bool(r.get("comunicacao_requisicao")),
    )


COLUNAS_CHECKLIST = (
    "id,requisicao_id,momento,combustivel,avarias,descricao_avarias,registrado_por,registrado_em"
)
COLUNAS_CHECKLIST_FOTO = "id,requisicao_id,momento,posicao,mime_type,tamanho_bytes,caminho"
COLUNAS_LOCALIZACAO = "momento,latitude,longitude,precisao_m,registrado_em,registrado_por"
_SET_LOCALIZACAO = frozenset(COLUNAS_LOCALIZACAO.split(","))
# `telefone` só sai nas rotas admin (lista/detalhe) e no webhook n8n; nunca em outra rota.
COLUNAS_PERFIL_ADMIN = "id,nome,unidade,role,ativo,telefone,criado_em,atualizado_em"
COLUNAS_CONVITE = (
    "id,email,role,unidade,criado_por,criado_em,expira_em,usado_em,usado_por,"
    "revogado_em,revogado_por"
)
COLUNAS_VEICULO_ADMIN = "id,descricao,placa,ativo,criado_em,atualizado_em,codigo_publico"
_SET_PERFIL = frozenset(COLUNAS_PERFIL_ADMIN.split(","))
_SET_CONVITE = frozenset(COLUNAS_CONVITE.split(","))
_SET_VEICULO = frozenset(COLUNAS_VEICULO_ADMIN.split(","))
_SET_ACESSO = frozenset(
    [
        "id",
        "usuario_id",
        "nome",
        "ocorrido_em",
        "metodo",
        "aal",
        "ip_mascarado",
        "ua_familia",
        "sessao_ref",
    ]
)

# Contrato da migration 15: lock_timeout curto no banco + nova tentativa em lock/deadlock.
CODIGOS_LOCK = frozenset({"55P03", "40P01", "40001"})  # lock, deadlock, serialização
ESPERAS_LOCK = (0.2, 0.5)  # segundos entre as 3 tentativas
_dormir = time.sleep  # substituível nos testes

MSG_OCUPADO = "O sistema está ocupado no momento. Tente novamente em instantes."
MSG_OCUPADO_ADMIN = "O sistema está processando outra alteração administrativa. Tente novamente."
# Orçamento de tempo de uma escrita com retry: 3 x lock_timeout(5 s) + 0,7 s de espera ~ 15,7 s,
# abaixo do gunicorn --timeout 30. O timeout HTTP do PostgREST (20 s) fica acima desse orçamento
# por tentativa e abaixo do gunicorn.
TIMEOUT_POSTGREST = 20
LIMITE_LANCAMENTOS_KM = 10_000  # teto do cruzamento km x vigilante (relatórios)
LOTE_IN = 50  # ids por consulta `in (...)` (UUIDs longos: evita URL gigante)

MSG_KM_OBRIGATORIO = (
    "Informe a quilometragem: km_saida ao registrar a saída e km_chegada ao registrar a "
    "chegada (se a saída foi registrada sem km, envie km_saida e km_chegada juntos)."
)
MSG_KM_JA_GRAVADO = "A quilometragem já registrada não pode ser alterada."
MSG_KM_DESLIGADO = "O registro de km foi desligado; recarregue a tela."
MSG_MAPA_DESLIGADO = "O trajeto no mapa foi desligado; recarregue a tela."
MSG_KM_CHEGADA_MENOR = "O km de chegada não pode ser menor que o km de saída."
MSG_KM_INVALIDO = "Quilometragem inválida: use números inteiros, sem negativos."
MSG_KM_ESTOURO = "Quilometragem acima do valor máximo aceito (2147483647)."

MSG_MOTORISTA_DESLIGADO = "O perfil Motorista está desligado nas Configurações."
MSG_MOTORISTA_INVALIDO = (
    "O motorista informado não existe, está inativo ou não tem o perfil motorista."
)
MSG_REGISTRO_MOTORISTA_DESLIGADO = (
    "O registro de saída e chegada pelo motorista está desligado nas Configurações."
)
MSG_LOCALIZACAO_OBRIGATORIA = (
    "Informe a localização (latitude e longitude) para registrar a saída ou a chegada."
)
MSG_REGISTRO_INVALIDO = "Não foi possível registrar: viagem ou momento inválido."
MSG_DEP_MOTORISTA_REGISTRA = "'Motorista registra' exige o perfil Motorista ligado."
MSG_DEP_LOCALIZACAO = "'Localização do motorista' exige 'Motorista registra' ligado."
MSG_DEP_VIGILANTE_KM = "'KM pelo vigilante' exige a Quilometragem ligada."
MSG_DEP_VIGILANTE_KM_DESLIGAR = "Desligue 'KM pelo vigilante' antes de desligar a Quilometragem."
MSG_DEP_AUTORIZADOR_KM = "'KM pelo autorizador' exige a Quilometragem ligada."
MSG_DEP_AUTORIZADOR_KM_DESLIGAR = (
    "Desligue 'KM pelo autorizador' antes de desligar a Quilometragem."
)
MSG_DEP_MOTORISTA_KM_QUILOMETRAGEM = "O KM do motorista exige a Quilometragem ligada."
MSG_DEP_MOTORISTA_KM_REGISTRA = (
    "O KM do motorista exige o registro de saída e chegada pelo motorista ligado."
)
MSG_DEP_MOTORISTA_KM_DESLIGAR_QUILOMETRAGEM = (
    "Desligue o KM do motorista antes de desligar a Quilometragem."
)
MSG_DEP_MOTORISTA_KM_DESLIGAR_REGISTRA = (
    "Desligue o KM do motorista antes de desligar o registro de saída e chegada pelo motorista."
)
# CK (corrida entre dois admins): não dá para saber o sentido; cita as duas dependências.
MSG_DEP_MOTORISTA_KM_CK = (
    "O KM do motorista exige a Quilometragem e o registro de saída e chegada pelo motorista "
    "ligados. Desligue o KM do motorista antes de desligar qualquer um deles."
)


def _dep_motorista_km(texto: str) -> DependenciaRecurso:
    """AG010 do KM do motorista: escolhe a mensagem fixa pelo sentido e pela dependência."""
    t = texto.lower()
    quilometragem = "quilometragem" in t
    if "desligue" in t:
        return DependenciaRecurso(
            MSG_DEP_MOTORISTA_KM_DESLIGAR_QUILOMETRAGEM
            if quilometragem
            else MSG_DEP_MOTORISTA_KM_DESLIGAR_REGISTRA
        )
    return DependenciaRecurso(
        MSG_DEP_MOTORISTA_KM_QUILOMETRAGEM if quilometragem else MSG_DEP_MOTORISTA_KM_REGISTRA
    )


MSG_CHECKLIST_SAIDA = "O checklist de saída é obrigatório antes de registrar a saída."
MSG_CHECKLIST_CHEGADA = "O checklist de chegada é obrigatório antes de registrar a chegada."
MSG_CHECKLIST_JANELA = (
    "O checklist não pode ser registrado agora: a saída só aceita checklist com a requisição "
    "autorizada e a chegada, com a requisição em uso."
)
MSG_CHECKLIST_DUPLICADO = "Já existe checklist registrado para este momento."
MSG_CHECKLIST_INVALIDO = "Os dados do checklist não são válidos."
MSG_CHECKLIST_MAX_FOTOS = "O checklist aceita no máximo 6 fotos."

MSG_FOTO_INVALIDA = "A foto enviada não é válida."
MSG_FOTO_REPETIDA = "Esta foto já foi registrada. Envie a foto novamente."

MSG_PAINEL_INVALIDO = (
    "Parâmetros do painel inválidos: informe um período de até 366 dias e a "
    "granularidade dia, semana ou mes."
)
MSG_RELATORIO_INVALIDO = (
    "Parâmetros do relatório inválidos: informe um período de até 366 dias e um agrupamento válido."
)
MSG_EMAIL = "Informe um e-mail institucional (@agu.gov.br) ou Gmail."
MSG_TELEFONE = "Telefone inválido: use DDI 55 + DDD + número, ex.: 5561999998888."


def _inteiro_do_rpc(dados: Any, chave: str, rpc: str) -> int:
    valor = dados.get(chave) if isinstance(dados, dict) else None
    if not isinstance(valor, int) or isinstance(valor, bool):
        log.error("erro_banco resposta_invalida rpc=%s", rpc)
        raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
    return valor


def filtrar_colunas(linha: dict[str, Any]) -> dict[str, Any]:
    """Só as colunas públicas de COLUNAS_REQ (evita vazar colunas futuras da tabela)."""
    return {k: v for k, v in linha.items() if k in COLUNAS_REQ_SET}


def traduzir_erro_banco(e: APIError, *, admin: bool = False) -> ErroApi:
    """Converte erro do PostgREST/Postgres em erro de API com mensagem clara."""
    codigo = str(getattr(e, "code", "") or "")
    texto = f"{getattr(e, 'message', '')} {getattr(e, 'details', '')}"
    if codigo == "AG062":  # avaliação desligada entre a leitura da flag e a gravação
        return RecursoDesligado(MSG_AVALIACAO_DESLIGADA)
    if codigo == "AG063":
        return NaoEncontrado("Requisição não encontrada.")
    if codigo == "AG064":
        return TransicaoInvalida(MSG_AVALIACAO_NAO_CONCLUIDA)
    if codigo == "AG065":
        return Conflito(MSG_AVALIACAO_PRAZO, "avaliacao_prazo_encerrado")
    if codigo == "23505" and "avaliacoes_viagem" in texto:  # PK: uma avaliação por requisição
        return Conflito(MSG_AVALIACAO_DUPLICADA, "viagem_ja_avaliada")
    if codigo == "AG066":  # mensagens desligadas entre a leitura da flag e a chamada
        return RecursoDesligado(MSG_MENSAGENS_DESLIGADAS)
    if codigo == "AG067":  # inexistente ou sem acesso: mesma resposta
        return NaoEncontrado(MSG_REQUISICAO)
    if codigo == "AG068":
        return Conflito(MSG_ENCERRADA, "requisicao_encerrada")
    if codigo == "AG069":
        return Conflito(MSG_JA_OCULTADA, "mensagem_ja_ocultada")
    if codigo == "23505" and INDICE_VEICULO_ABERTO in texto:
        return VeiculoOcupado(MSG_VEICULO_OCUPADO)
    if codigo == "23505":
        if "perfil_fotos" in texto or "uq_perfil_fotos_ativa" in texto:  # PK repetida (p_id)
            return Conflito(MSG_FOTO_REPETIDA, "foto_ja_registrada")
        if "uq_checklists_requisicao_momento" in texto:
            return Conflito(MSG_CHECKLIST_DUPLICADO, "checklist_ja_registrado")
        if "checklist_fotos" in texto:  # uq_checklist_fotos_posicao ou PK (foto repetida)
            return RequisicaoInvalida("Há fotos repetidas no checklist.", "checklist_invalido")
        if "ux_veiculos_placa" in texto:
            return PlacaDuplicada("Já existe um veículo cadastrado com esta placa.")
        if "ux_convites_email_aberto" in texto:
            return ConviteAbertoExistente(
                "Já existe um convite em aberto para este e-mail. "
                "Reenvie ou revogue o convite atual antes de criar outro."
            )
        if "ux_convites_token_hash" in texto:  # colisão de token: praticamente impossível
            log.error("erro_banco codigo=23505 token_hash_repetido")
            return ErroInterno("Não foi possível reenviar o convite. Tente novamente.")
        if "perfis_pkey" in texto:
            return Conflito("Esta conta já possui perfil de acesso.", "perfil_existente")
        return Conflito("Já existe um registro com estes dados.")
    if codigo == "AG023":  # dashboards: janela ou granularidade inválida (mensagem fixa)
        return RequisicaoInvalida(MSG_PAINEL_INVALIDO, "painel_parametros_invalidos")
    if codigo == "AG024":  # envio de relatório: destinatário ausente ou inativo
        return DestinatarioInvalido("O destinatário não existe ou está inativo.")
    if codigo == "AG025" and "usu" in texto.lower():  # cota por usuário (mensagem do banco)
        return CotaEnvioExcedida(
            "Você atingiu o limite de envios de relatórios por e-mail por hora. "
            "Tente novamente mais tarde."
        )
    if codigo == "AG025":  # cota global de envios por hora
        return CotaEnvioExcedida("Limite de envios por e-mail por hora atingido. Tente mais tarde.")
    if codigo == "AG026":
        return RecursoDesligado("O envio de relatórios por e-mail está desligado.")
    if codigo == "AG027":
        return RequisicaoInvalida("Parâmetros do envio por e-mail inválidos.", "envio_invalido")
    if codigo == "AG028":
        return NaoEncontrado("Envio não encontrado.")
    if codigo == "AG029":  # notificação inexistente ou de outro usuário (mesma resposta)
        return NaoEncontrado("Notificação não encontrada.")
    if codigo == "AG030":
        return RequisicaoInvalida("Parâmetros da notificação inválidos.", "notificacao_invalida")
    if codigo == "AG017":  # foto: usuário inexistente ou inativo (mensagem fixa)
        return SemPermissao("Conta sem acesso ao sistema.", codigo="conta_inativa")
    if codigo == "AG022":  # remoção de foto alheia por quem não é admin ativo
        return SemPermissao("Você não tem permissão para esta ação.")
    if codigo == "23514" and "ck_perfil_fotos_" in texto:
        return RequisicaoInvalida(MSG_FOTO_INVALIDA, "foto_invalida")
    if codigo == "AG012":
        return RequisicaoInvalida(MSG_KM_OBRIGATORIO, "km_obrigatorio")
    if codigo == "AG046":  # km com o recurso (ou a flag do papel) desligado: mensagem fixa
        return Conflito(MSG_KM_DESLIGADO, "km_desligado")
    if codigo == "AG004" and "uilometragem" in texto:
        return Conflito(MSG_KM_JA_GRAVADO, "km_ja_registrado")
    if codigo == "23514" and "ck_requisicoes_km_chegada_maior_igual_saida" in texto:
        return RequisicaoInvalida(MSG_KM_CHEGADA_MENOR, "km_invalido")
    if codigo == "23514" and "ck_requisicoes_km_" in texto:
        return RequisicaoInvalida(MSG_KM_INVALIDO, "km_invalido")
    if codigo == "22003":
        return RequisicaoInvalida(MSG_KM_ESTOURO, "km_invalido")
    if codigo == "AG013":
        msg = MSG_CHECKLIST_CHEGADA if "chegada" in texto.lower() else MSG_CHECKLIST_SAIDA
        return ChecklistObrigatorio(msg)
    if codigo == "AG014":
        return ChecklistForaDaJanela(MSG_CHECKLIST_JANELA)
    if codigo == "AG003" and "checklist" in texto.lower():
        return Conflito("Um checklist registrado não pode ser alterado.", "checklist_imutavel")
    if codigo == "AG003" and "excluir sauda" in texto.lower():  # exclusão de saudação não rejeitada
        return TransicaoInvalida("Só é possível excluir uma frase de saudação rejeitada.")
    if codigo == "23514" and "ck_checklist_fotos_posicao" in texto:
        return RequisicaoInvalida(MSG_CHECKLIST_MAX_FOTOS, "checklist_invalido")
    if codigo == "23514" and "ck_checklist" in texto:
        return RequisicaoInvalida(MSG_CHECKLIST_INVALIDO, "checklist_invalido")
    if codigo == "22P02" and "nivel_combustivel" in texto:
        return RequisicaoInvalida("Nível de combustível inválido.", "checklist_invalido")
    if codigo in ("AG060", "AG061"):  # dados: arquivo/estrutura inválida (texto fixo do banco)
        return RequisicaoInvalida(
            str(getattr(e, "message", "") or "Arquivo de dados inválido.")[:200],
            "arquivo_invalido",
        )
    if codigo == "AG050":  # passkey: parâmetros inválidos (mensagem fixa, sem eco)
        return RequisicaoInvalida("Dados da passkey inválidos.", "passkey_invalida")
    if codigo == "AG051":  # passkey: perfil inexistente ou inativo
        return SemPermissao("Conta sem acesso ao sistema.", codigo="conta_inativa")
    if codigo == "AG052":
        return Conflito(
            "Você atingiu o limite de 10 passkeys ativas. Revogue uma para cadastrar outra.",
            "passkey_limite",
        )
    if codigo == "AG053":
        return ErroApi(
            "Muitas tentativas com passkeys. Tente novamente mais tarde.",
            "passkey_muitas_tentativas",
            429,
        )
    if codigo == "AG054":
        return RequisicaoInvalida("Não foi possível validar a passkey.", "passkey_invalida")
    if codigo == "AG055":
        return Conflito("Esta passkey já está cadastrada.", "passkey_ja_cadastrada")
    if codigo == "AG001":
        return TransicaoInvalida("A requisição não está em um estado que permita esta ação.")
    if codigo == "AG002":
        return SemPermissao("Você não tem permissão para esta ação.")
    if codigo == "AG011":
        return VeiculoIndisponivel("Veículo inexistente ou inativo.")
    if codigo == "AG005":
        return ConviteEncerrado("Este convite já foi utilizado ou revogado.")
    if codigo == "AG006":
        return ConviteExpirado("Este convite expirou. Peça ao administrador um novo convite.")
    if codigo == "AG007":
        return ConviteInvalido("Convite inválido.")
    if codigo == "AG038":  # reenvio: convite já usado/revogado ou perdeu a corrida
        return ConviteEncerrado("Este convite já foi utilizado ou revogado.")
    if codigo == "AG039":  # parâmetros gerados pelo próprio backend: bug nosso, sem detalhe
        log.error("erro_banco codigo=AG039")
        return ErroInterno("Não foi possível reenviar o convite. Tente novamente.")
    if codigo == "AG008":
        return AutoAlteracaoProibida(
            "O administrador não pode alterar o próprio papel nem desativar a si mesmo."
        )
    if codigo == "AG009":
        return UltimoAdmin("Deve existir ao menos um administrador ativo.")
    if codigo == "AG031":  # motorista inexistente, inativo ou sem o perfil
        return RequisicaoInvalida(MSG_MOTORISTA_INVALIDO, "motorista_invalido")
    if codigo == "AG032":
        return TransicaoInvalida(
            "O motorista só pode ser atribuído a uma requisição autorizada ou em uso."
        )
    if codigo == "AG033":
        return RecursoDesligado(MSG_MOTORISTA_DESLIGADO)
    if codigo == "AG034":  # registro pelo motorista (ou sua localização) desligado
        return RecursoDesligado(MSG_REGISTRO_MOTORISTA_DESLIGADO)
    if codigo == "AG035":  # não é o motorista designado: mesma resposta de viagem inexistente
        return NaoEncontrado("Viagem não encontrada.")
    if codigo == "AG036":  # mensagem fixa: nunca ecoa as coordenadas
        return RequisicaoInvalida(MSG_LOCALIZACAO_OBRIGATORIA, "localizacao_obrigatoria")
    if codigo == "AG037":
        return RequisicaoInvalida(MSG_REGISTRO_INVALIDO, "registro_invalido")
    if codigo == "AG040":  # autodecisão com `autorizador_decide_propria` desligada
        return SemPermissao(MSG_DECIDIR_PROPRIA)
    if codigo == "AG041":  # arquivar requisição ainda aberta (mensagem fixa)
        return TransicaoInvalida(MSG_ARQUIVAR_ABERTA)
    if codigo == "AG047":  # trajeto no mapa desligado entre a leitura da flag e a gravação
        return RecursoDesligado(MSG_MAPA_DESLIGADO)
    if codigo == "23514" and "ck_configuracoes_motorista_km" in texto:
        return DependenciaRecurso(MSG_DEP_MOTORISTA_KM_CK)
    if codigo == "AG010" and "km do motorista" in texto.lower():
        return _dep_motorista_km(texto)
    if codigo == "23514" and "ck_configuracoes_vigilante" in texto:
        return DependenciaRecurso(MSG_DEP_VIGILANTE_KM_DESLIGAR)
    if codigo == "AG010" and "vigilante" in texto.lower():
        return DependenciaRecurso(MSG_DEP_VIGILANTE_KM)
    if codigo == "23514" and "ck_configuracoes_autorizador_km" in texto:
        return DependenciaRecurso(MSG_DEP_AUTORIZADOR_KM_DESLIGAR)
    if codigo == "AG010" and "autorizador" in texto.lower():
        desligar = "desligue" in texto.lower()
        return DependenciaRecurso(
            MSG_DEP_AUTORIZADOR_KM_DESLIGAR if desligar else MSG_DEP_AUTORIZADOR_KM
        )
    if codigo == "23514" and "ck_configuracoes_localizacao" in texto:
        return DependenciaRecurso(MSG_DEP_LOCALIZACAO)
    if codigo == "23514" and "ck_configuracoes_motorista" in texto:
        return DependenciaRecurso(MSG_DEP_MOTORISTA_REGISTRA)
    if codigo == "AG010" and "localiza" in texto.lower():
        return DependenciaRecurso(MSG_DEP_LOCALIZACAO)
    if codigo == "AG010" and "motorista" in texto.lower():
        return DependenciaRecurso(MSG_DEP_MOTORISTA_REGISTRA)
    if codigo == "AG010" or (codigo == "23514" and "ck_configuracoes_abastecimento" in texto):
        return DependenciaRecurso("Abastecimento e manutenção exigem a Quilometragem ligada.")
    if codigo == "23514" and "ck_convites_email_dominio" in texto:
        return RequisicaoInvalida(MSG_EMAIL)
    if codigo == "23514" and ("ck_perfis_telefone" in texto or "ck_convites_telefone" in texto):
        return RequisicaoInvalida(MSG_TELEFONE, campo="telefone")
    if codigo in CODIGOS_LOCK:
        return SistemaOcupado(MSG_OCUPADO_ADMIN if admin else MSG_OCUPADO)
    if codigo == "23502":  # not_null_violation: resposta fixa; a mensagem pode citar coluna/valor
        log.warning("erro_banco codigo=%s", codigo)
        return RequisicaoInvalida("Há campos obrigatórios não preenchidos.")
    if codigo in {"AG004", "23514", "22P02", "23503", "22023"}:
        return RequisicaoInvalida("Os dados enviados não são válidos para esta operação.")
    # Só o código vai ao log: a mensagem pode trazer dados pessoais.
    log.error("erro_banco codigo=%s", codigo)
    return ErroInterno("Serviço de dados indisponível. Tente novamente.")


# Falhas em que o pedido comprovadamente NÃO saiu (a conexão nem foi estabelecida): repetir é
# seguro para qualquer método, inclusive escrita. Não entram aqui RemoteProtocolError ("Server
# disconnected without sending a response"), ReadError nem ReadTimeout: o pedido já foi enviado e
# a escrita pode ter sido aplicada (auditoria/notificação duplicada, transição dada como erro).
# Os GET já são repetidos pelo próprio postgrest-py (send_with_retry); repetir de novo aqui só
# somaria esperas. A causa raiz do "F5 resolve" (conexão HTTP/2 ociosa derrubada) é tratada em
# `cliente_http` (HTTP/1.1 + keep-alive curto).
_ERROS_SEM_ENVIO = (httpx.ConnectError, httpx.ConnectTimeout)


def _exec(  # noqa: UP047
    fn: Callable[[], T], *, repetir_lock: bool = False, admin: bool = False
) -> T:
    """Executa e traduz erros. `repetir_lock`: nova tentativa em 55P03/40P01 (escritas).
    `admin`: usa a mensagem de ocupado das rotas administrativas.

    Cada tentativa é uma transação nova no PostgREST; a anterior foi desfeita, então repetir
    o comando único é seguro. Só o código SQLSTATE vai ao log. Falha de conexão em que o pedido
    nem saiu (ver `_ERROS_SEM_ENVIO`) repete uma única vez por chamada.
    """
    tentativas = len(ESPERAS_LOCK) + 1 if repetir_lock else 1
    rede_repetida = False
    n = 0
    while n < tentativas:
        try:
            return fn()
        except _ERROS_SEM_ENVIO as e:
            # O pedido não chegou a ser enviado: repete UMA vez por chamada (conexão nova);
            # a 2ª falha vira o erro genérico.
            if not rede_repetida:
                rede_repetida = True
                log.warning("conexao_repetindo tipo=%s", type(e).__name__)
                continue
            log.error("erro_acesso_dados tipo=%s", type(e).__name__)
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.") from None
        except APIError as e:
            if str(getattr(e, "code", "") or "") in CODIGOS_LOCK and n < tentativas - 1:
                log.warning("lock_repetindo tentativa=%d", n + 1)
                _dormir(ESPERAS_LOCK[n])
                n += 1
                continue
            raise traduzir_erro_banco(e, admin=admin) from None
        except ErroApi:
            raise
        except Exception as e:  # rede, timeout etc.
            log.error("erro_acesso_dados tipo=%s", type(e).__name__)
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.") from None
    raise AssertionError("inalcançável")  # pragma: no cover


def _so(linha: dict[str, Any], colunas: frozenset[str]) -> dict[str, Any]:
    return {k: v for k, v in linha.items() if k in colunas}


class SupabaseRepositorio:
    def __init__(self, url: str, service_role_key: str) -> None:
        self._c: Client = criar_cliente_supabase(url, service_role_key, timeout=TIMEOUT_POSTGREST)

    def obter_perfil(self, usuario_id: str) -> Perfil | None:
        res = _exec(
            lambda: self._c.table("perfis")
            .select("id,nome,unidade,role,ativo")
            .eq("id", usuario_id)
            .limit(1)
            .execute()
        )
        if not res.data:
            return None
        r = res.data[0]
        return Perfil(r["id"], r["nome"], r["unidade"], r["role"], bool(r["ativo"]))

    def ler_configuracoes(self) -> Configuracoes:
        res = _exec(
            lambda: self._c.table("configuracoes").select(COLUNAS_CONFIG).limit(1).execute()
        )
        if not res.data:
            # Fail-closed: a linha única nunca some em operação normal (check + triggers no
            # banco). Sem ela, tratar "tudo desligado" dispensaria o MFA; melhor recusar.
            log.error("configuracoes_sem_linha")
            raise ErroInterno("Configurações indisponíveis. Tente novamente.")
        return _configuracoes(res.data[0])

    def listar_veiculos(self) -> list[dict[str, Any]]:
        res = _exec(
            lambda: self._c.table("veiculos")
            .select("id,descricao,placa")
            .eq("ativo", True)
            .order("descricao")
            .execute()
        )
        return list(res.data)

    def obter_veiculo(self, veiculo_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("veiculos")
            .select(COLUNAS_VEICULO_ADMIN)
            .eq("id", veiculo_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def obter_veiculo_ativo_por_codigo(self, codigo: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("veiculos")
            .select("id,descricao,placa")  # nunca devolve o próprio código
            .eq("codigo_publico", codigo)
            .eq("ativo", True)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def veiculos_ocupados(self) -> set[str]:
        res = _exec(
            lambda: self._c.table("requisicoes")
            .select("veiculo_id")
            .in_("status", ["solicitada", "autorizada", "em_uso"])
            .execute()
        )
        return {r["veiculo_id"] for r in res.data}

    def veiculo_ocupado(self, veiculo_id: str) -> bool:
        res = _exec(
            lambda: self._c.table("requisicoes")
            .select("id")
            .eq("veiculo_id", veiculo_id)
            .in_("status", ["solicitada", "autorizada", "em_uso"])
            .limit(1)
            .execute()
        )
        return bool(res.data)

    def inserir_requisicao(self, dados: dict[str, Any]) -> Requisicao:
        res = _exec(lambda: self._c.table("requisicoes").insert(dados).execute(), repetir_lock=True)
        return filtrar_colunas(res.data[0])

    def criar_requisicao_com_trajeto(
        self, dados: dict[str, Any], trajeto: dict[str, Any]
    ) -> Requisicao:
        # Todos os parâmetros vão sempre (a RPC não tem default): `p_observacao` pode ser null.
        params = {f"p_{c}": dados[c] for c in CAMPOS_REQ_RPC}
        params |= {f"p_{c}": trajeto[c] for c in CAMPOS_TRAJETO}
        res = _exec(
            lambda: self._c.rpc("criar_requisicao_com_trajeto", params).execute(),
            repetir_lock=True,
        )
        linha: Any = res.data
        if not isinstance(linha, dict):
            log.error("erro_banco resposta_invalida rpc=criar_requisicao_com_trajeto")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return filtrar_colunas(linha)

    def _trajeto(self, colunas: tuple[str, ...], requisicao_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("requisicoes_trajetos")
            .select(",".join(colunas))
            .eq("requisicao_id", requisicao_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def obter_trajeto(self, requisicao_id: str) -> dict[str, Any] | None:
        return self._trajeto(CAMPOS_TRAJETO, requisicao_id)

    def resumo_trajeto(self, requisicao_id: str) -> dict[str, Any] | None:
        return self._trajeto(CAMPOS_TRAJETO_RESUMO, requisicao_id)

    def duracoes_trajetos(self, requisicao_ids: set[str]) -> dict[str, int]:
        if not requisicao_ids:
            return {}
        res = _exec(
            lambda: self._c.table("requisicoes_trajetos")
            .select("requisicao_id,duracao_s")
            .in_("requisicao_id", sorted(requisicao_ids))
            .execute()
        )
        return {t["requisicao_id"]: t["duracao_s"] for t in res.data or []}

    def avaliar_viagem(
        self, requisicao_id: str, usuario_id: str, nota: int, comentario: str | None
    ) -> None:
        params = {
            "p_requisicao_id": requisicao_id,
            "p_usuario_id": usuario_id,
            "p_nota": nota,
            "p_comentario": comentario,
        }
        _exec(lambda: self._c.rpc("avaliar_viagem", params).execute(), repetir_lock=True)

    def obter_avaliacao(self, requisicao_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("avaliacoes_viagem")
            .select(",".join(CAMPOS_AVALIACAO))
            .eq("requisicao_id", requisicao_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def enviar_mensagem(self, requisicao_id: str, autor_id: str, texto: str) -> None:
        params = {"p_requisicao_id": requisicao_id, "p_autor_id": autor_id, "p_texto": texto}

        def _executar() -> Any:
            try:
                return self._c.rpc("enviar_mensagem", params).execute()
            except APIError as e:
                # Só aqui 23514 é o texto; o detalhe do banco (que o traria) é descartado.
                if str(getattr(e, "code", "") or "") == "23514":
                    raise RequisicaoInvalida(
                        MSG_MENSAGEM_TEXTO, "mensagem_invalida", campo="texto"
                    ) from None
                raise

        _exec(_executar, repetir_lock=True)

    def listar_mensagens(self, requisicao_id: str, usuario_id: str) -> list[dict[str, Any]]:
        params = {"p_requisicao_id": requisicao_id, "p_usuario_id": usuario_id}
        res = _exec(lambda: self._c.rpc("listar_mensagens", params).execute())
        return [{c: m.get(c) for c in CAMPOS_MENSAGEM} for m in res.data or []]

    def ocultar_mensagem(self, mensagem_id: str, admin_id: str) -> str:
        params = {"p_mensagem_id": mensagem_id, "p_admin_id": admin_id}
        res = _exec(lambda: self._c.rpc("ocultar_mensagem", params).execute(), repetir_lock=True)
        dados = res.data[0] if isinstance(res.data, list) and res.data else res.data
        if not isinstance(dados, dict) or not dados.get("requisicao_id"):
            log.error("erro_banco resposta_invalida rpc=ocultar_mensagem")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return str(dados["requisicao_id"])

    def obter_requisicao(self, requisicao_id: str) -> Requisicao | None:
        res = _exec(
            lambda: self._c.table("requisicoes")
            .select(COLUNAS_REQ)
            .eq("id", requisicao_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def obter_requisicao_completa(self, requisicao_id: str) -> Requisicao | None:
        """Linha INTEIRA (select *): só para o webhook n8n (detalhes e resumo); nunca vai à API."""
        res = _exec(
            lambda: self._c.table("requisicoes")
            .select("*")
            .eq("id", requisicao_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def obter_veiculo_completo(self, veiculo_id: str) -> dict[str, Any] | None:
        """Linha INTEIRA do veículo (select *): só para o webhook n8n; nunca vai à API."""
        res = _exec(
            lambda: self._c.table("veiculos").select("*").eq("id", veiculo_id).limit(1).execute()
        )
        return res.data[0] if res.data else None

    def listar_requisicoes(
        self,
        *,
        usuario_id: str | None,
        status: str | None,
        limite: int,
        offset: int,
        motorista_id: str | None = None,
        ou_status: tuple[str, ...] | None = None,
        ou_registrada_por: str | None = None,
        arquivador_id: str | None = None,
        arquivadas: bool | None = None,
        busca: str | None = None,
        veiculo_id: str | None = None,
        unidade: str | None = None,
        ordem: tuple[str, bool] = ("criado_em", True),
    ) -> list[Requisicao]:
        coluna, desc = ordem
        if coluna not in _COLUNAS_ORDEM:  # defesa em profundidade: o service já usa allowlist
            raise ValueError("ordenação fora da allowlist")

        def consulta() -> Any:
            q = self._c.table("requisicoes").select(
                _colunas_arquivadas(COLUNAS_REQ, arquivador_id, arquivadas)
            )
            q = _filtro_arquivadas(q, arquivador_id, arquivadas)
            q = _filtros_lista(
                q,
                usuario_id=usuario_id,
                status=status,
                motorista_id=motorista_id,
                ou_status=ou_status,
                ou_registrada_por=ou_registrada_por,
                busca=busca,
                veiculo_id=veiculo_id,
                unidade=unidade,
            )
            q = q.order(coluna, desc=desc)
            if coluna != "criado_em":
                q = q.order("criado_em", desc=True)
            return q.order("id").range(offset, offset + limite - 1).execute()

        return [filtrar_colunas(r) for r in _exec(consulta).data]

    def contar_requisicoes(
        self,
        *,
        usuario_id: str | None,
        status: str | None,
        motorista_id: str | None = None,
        ou_status: tuple[str, ...] | None = None,
        ou_registrada_por: str | None = None,
        arquivador_id: str | None = None,
        arquivadas: bool | None = None,
        busca: str | None = None,
        veiculo_id: str | None = None,
        unidade: str | None = None,
    ) -> int:
        def consulta() -> Any:
            q = (
                self._c.table("requisicoes")
                .select(_colunas_arquivadas("id", arquivador_id, arquivadas), count="exact")  # type: ignore[arg-type]
                .limit(1)
            )
            q = _filtro_arquivadas(q, arquivador_id, arquivadas)
            return _filtros_lista(
                q,
                usuario_id=usuario_id,
                status=status,
                motorista_id=motorista_id,
                ou_status=ou_status,
                ou_registrada_por=ou_registrada_por,
                busca=busca,
                veiculo_id=veiculo_id,
                unidade=unidade,
            ).execute()

        return int(_exec(consulta).count or 0)

    def listar_calendario(
        self,
        *,
        inicio: str,
        fim: str,
        usuario_id: str | None,
        motorista_id: str | None,
        ou_status: tuple[str, ...] | None,
        ou_registrada_por: str | None,
        limite: int,
    ) -> list[dict[str, Any]]:
        def consulta() -> Any:
            q = self._c.table("requisicoes").select(COLUNAS_CALENDARIO)
            q = _filtros_lista(
                q,
                usuario_id=usuario_id,
                status=None,
                motorista_id=motorista_id,
                ou_status=ou_status,
                ou_registrada_por=ou_registrada_por,
                extra_ou=_expr_janela_calendario(inicio, fim),
            )
            q = q.in_("status", ["solicitada", "autorizada", "em_uso", "concluida"])
            return q.order("hora_saida").order("id").limit(limite).execute()

        return [_so(r, _SET_CALENDARIO) for r in _exec(consulta).data]

    def rotulos_veiculos(self, ids: set[str]) -> dict[str, str]:
        if not ids:
            return {}
        res = _exec(
            lambda: self._c.table("veiculos")
            .select("id,descricao,placa")
            .in_("id", sorted(ids))
            .execute()
        )
        return {r["id"]: rotulo_veiculo(r) for r in res.data}

    def arquivar_requisicao(self, usuario_id: str, requisicao_id: str) -> None:
        # INSERT ... ON CONFLICT DO NOTHING: toque duplo ou corrida entre duas chamadas não
        # gera erro (a PK composta garante uma só linha). O gatilho recusa requisição aberta.
        _exec(
            lambda: self._c.table(TABELA_ARQUIVADAS)
            .upsert(
                {"usuario_id": usuario_id, "requisicao_id": requisicao_id},
                on_conflict="usuario_id,requisicao_id",
                ignore_duplicates=True,
            )
            .execute(),
            repetir_lock=True,
        )

    def desarquivar_requisicao(self, usuario_id: str, requisicao_id: str) -> None:
        _exec(
            lambda: self._c.table(TABELA_ARQUIVADAS)
            .delete()
            .eq("usuario_id", usuario_id)
            .eq("requisicao_id", requisicao_id)
            .execute(),
            repetir_lock=True,
        )

    def ids_arquivados(self, usuario_id: str, ids: set[str]) -> set[str]:
        if not ids:
            return set()
        achados: set[str] = set()
        lista = sorted(ids)
        for i in range(0, len(lista), LOTE_IN):  # URL curta: ids em blocos
            bloco = lista[i : i + LOTE_IN]
            res = _exec(
                lambda b=bloco: self._c.table(TABELA_ARQUIVADAS)  # type: ignore[misc]
                .select("requisicao_id")
                .eq("usuario_id", usuario_id)
                .in_("requisicao_id", b)
                .execute()
            )
            achados.update(r["requisicao_id"] for r in res.data)
        return achados

    def nomes_perfis(self, ids: set[str]) -> dict[str, str]:
        if not ids:
            return {}
        res = _exec(
            lambda: self._c.table("perfis").select("id,nome").in_("id", sorted(ids)).execute()
        )
        return {r["id"]: r["nome"] for r in res.data}

    def contatos_perfis(self, ids: set[str]) -> dict[str, dict[str, Any]]:
        if not ids:
            return {}
        res = _exec(
            lambda: self._c.table("perfis")
            .select("id,nome,telefone")
            .in_("id", sorted(ids))
            .execute()
        )
        return {
            str(r["id"]): {"nome": r.get("nome"), "telefone": r.get("telefone")} for r in res.data
        }

    def descricoes_veiculos(self, ids: set[str]) -> dict[str, str]:
        if not ids:
            return {}
        res = _exec(
            lambda: self._c.table("veiculos")
            .select("id,descricao")
            .in_("id", sorted(ids))
            .execute()
        )
        return {r["id"]: r["descricao"] for r in res.data}

    def obter_requisicoes_por_ids(self, ids: list[str]) -> list[Requisicao]:
        saida: list[Requisicao] = []
        for i in range(0, len(ids), LOTE_IN):  # URL curta: ids em blocos
            bloco = ids[i : i + LOTE_IN]
            res = _exec(
                lambda b=bloco: self._c.table("requisicoes")  # type: ignore[misc]
                .select(COLUNAS_REQ)
                .in_("id", b)
                .execute()
            )
            saida.extend(res.data)
        return saida

    # -- dashboards (migration 20261108120000; só via RPC, service_role) -------------------
    def _rpc_painel(self, nome: str, params: dict[str, Any]) -> dict[str, Any]:
        res = _exec(lambda: self._c.rpc(nome, params).execute())
        if not isinstance(res.data, dict):
            log.error("erro_banco resposta_painel_invalida rpc=%s", nome)
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return res.data

    def dash_operacao_agora(self, *, unidade: str | None, veiculo: str | None) -> dict[str, Any]:
        return self._rpc_painel("dash_operacao_agora", {"p_unidade": unidade, "p_veiculo": veiculo})

    def dash_volume_desfecho(
        self,
        *,
        inicio: str,
        fim: str,
        unidade: str | None,
        veiculo: str | None,
        granularidade: str,
    ) -> dict[str, Any]:
        return self._rpc_painel(
            "dash_volume_desfecho",
            {
                "p_inicio": inicio,
                "p_fim": fim,
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_granularidade": granularidade,
            },
        )

    def dash_movimentacao_km(
        self,
        *,
        inicio: str,
        fim: str,
        unidade: str | None,
        veiculo: str | None,
        granularidade: str,
    ) -> dict[str, Any]:
        return self._rpc_painel(
            "dash_movimentacao_km",
            {
                "p_inicio": inicio,
                "p_fim": fim,
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_granularidade": granularidade,
            },
        )

    def _dash_janela(
        self, nome: str, inicio: str, fim: str, unidade: str | None, veiculo: str | None
    ) -> dict[str, Any]:
        return self._rpc_painel(
            nome,
            {"p_inicio": inicio, "p_fim": fim, "p_unidade": unidade, "p_veiculo": veiculo},
        )

    def dash_tempos_fluxo(
        self, *, inicio: str, fim: str, unidade: str | None, veiculo: str | None
    ) -> dict[str, Any]:
        return self._dash_janela("dash_tempos_fluxo", inicio, fim, unidade, veiculo)

    def dash_uso_unidade(
        self, *, inicio: str, fim: str, unidade: str | None, veiculo: str | None
    ) -> dict[str, Any]:
        return self._dash_janela("dash_uso_unidade", inicio, fim, unidade, veiculo)

    def dash_uso_veiculo(
        self, *, inicio: str, fim: str, unidade: str | None, veiculo: str | None
    ) -> dict[str, Any]:
        return self._dash_janela("dash_uso_veiculo", inicio, fim, unidade, veiculo)

    def dash_opcionais(
        self, *, inicio: str, fim: str, unidade: str | None, veiculo: str | None
    ) -> dict[str, Any]:
        return self._dash_janela("dash_opcionais", inicio, fim, unidade, veiculo)

    def dash_governanca(self) -> dict[str, Any]:
        return self._rpc_painel("dash_governanca", {})

    # -- relatórios (migration 20261109120000; RPCs jsonb, só service_role) -------------------
    def _rpc_relatorio(self, nome: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._rpc_painel(nome, params)
        except RequisicaoInvalida as e:
            if e.codigo != "painel_parametros_invalidos":
                raise
            raise RequisicaoInvalida(
                MSG_RELATORIO_INVALIDO, "relatorio_parametros_invalidos"
            ) from None

    def rel_movimentacao(
        self,
        *,
        inicio: str,
        fim: str,
        campo_data: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
        incluir_nomes: bool,
        incluir_trajeto: bool,
        limite: int,
        incluir_observacao: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "p_inicio": inicio,
            "p_fim": fim,
            "p_campo_data": campo_data,
            "p_unidade": unidade,
            "p_veiculo": veiculo,
            "p_usuario": usuario,
            "p_incluir_nomes": incluir_nomes,
            "p_incluir_trajeto": incluir_trajeto,
            "p_limite": limite,
        }
        if incluir_observacao:
            # Só enviado quando pedido: o RPC antigo (sem este parâmetro) segue funcionando até a
            # migration da observação ser aplicada.
            params["p_incluir_observacao"] = True
        return self._rpc_relatorio("rel_movimentacao", params)

    def _rel_agrupado(
        self,
        nome: str,
        inicio: str,
        fim: str,
        agrupar: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
    ) -> dict[str, Any]:
        return self._rpc_relatorio(
            nome,
            {
                "p_inicio": inicio,
                "p_fim": fim,
                "p_agrupar": agrupar,
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_usuario": usuario,
            },
        )

    def rel_resumo(
        self,
        *,
        inicio: str,
        fim: str,
        agrupar: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
    ) -> dict[str, Any]:
        return self._rel_agrupado("rel_resumo", inicio, fim, agrupar, unidade, veiculo, usuario)

    def rel_tempos(
        self,
        *,
        inicio: str,
        fim: str,
        agrupar: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
    ) -> dict[str, Any]:
        return self._rel_agrupado("rel_tempos", inicio, fim, agrupar, unidade, veiculo, usuario)

    def rel_pendencias(
        self,
        *,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
        incluir_nomes: bool,
        limite: int,
    ) -> dict[str, Any]:
        return self._rpc_relatorio(
            "rel_pendencias",
            {
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_limite": limite,
                "p_usuario": usuario,
                "p_incluir_nomes": incluir_nomes,
            },
        )

    def rel_auditoria(
        self, *, inicio: str, fim: str, acao: str | None, limite: int
    ) -> dict[str, Any]:
        return self._rpc_relatorio(
            "rel_auditoria",
            {"p_inicio": inicio, "p_fim": fim, "p_acao": acao, "p_limite": limite},
        )

    def lancamentos_vigilante_km(
        self,
        *,
        inicio: str,
        fim: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
        incluir_nomes: bool,
    ) -> dict[str, dict[str, Any]]:
        perfis = _exec(
            lambda: self._c.table("perfis").select("id,nome").eq("role", "vigilante").execute()
        ).data
        if not perfis:
            return {}
        nomes = {str(p["id"]): str(p["nome"]) for p in perfis}
        lista = ",".join(sorted(nomes))  # UUIDs lidos do banco, nunca texto do cliente

        def consulta() -> Any:
            q = (
                self._c.table("requisicoes")
                .select(
                    "id,veiculo_id,saida_real_em,km_saida,km_chegada,"
                    "saida_registrada_por,chegada_registrada_por"
                )
                .eq("status", "concluida")
                .gte("saida_real_em", inicio)
                .lt("saida_real_em", fim)
                .not_.is_("km_saida", "null")
                .not_.is_("km_chegada", "null")
                .or_(f"saida_registrada_por.in.({lista}),chegada_registrada_por.in.({lista})")
            )
            if unidade is not None:
                q = q.eq("unidade", unidade)
            if veiculo is not None:
                q = q.eq("veiculo_id", veiculo)
            if usuario is not None:
                q = q.eq("usuario_id", usuario)
            return q.order("saida_real_em").range(0, LIMITE_LANCAMENTOS_KM - 1).execute()

        saida: dict[str, dict[str, Any]] = {}
        for r in _exec(consulta).data:
            # Só conta quem registrou o campo E o km desse campo existe (a saída sem km de um
            # vigilante, completada pela equipe na chegada, não é lançamento dele).
            autores = [
                nomes[a]
                for a, km in (
                    (r["saida_registrada_por"], r["km_saida"]),
                    (r["chegada_registrada_por"], r["km_chegada"]),
                )
                if a in nomes and km is not None
            ]
            if not autores:
                continue
            saida[str(r["id"])] = {
                "veiculo_id": r["veiculo_id"],
                "saida_real_em": r["saida_real_em"],
                "lancado_por": " e ".join(dict.fromkeys(autores)) if incluir_nomes else None,
            }
        return saida

    def rel_opcionais_km(
        self,
        *,
        inicio: str,
        fim: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
        limite: int,
    ) -> dict[str, Any]:
        return self._rpc_relatorio(
            "rel_opcionais_km",
            {
                "p_inicio": inicio,
                "p_fim": fim,
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_usuario": usuario,
                "p_limite": limite,
            },
        )

    def rel_opcionais_avarias(
        self,
        *,
        inicio: str,
        fim: str,
        unidade: str | None,
        veiculo: str | None,
        usuario: str | None,
        limite: int,
    ) -> dict[str, Any]:
        # `p_incluir_descricao` NUNCA é enviado como true: o texto livre pode ter dado pessoal.
        return self._rpc_relatorio(
            "rel_opcionais_avarias",
            {
                "p_inicio": inicio,
                "p_fim": fim,
                "p_unidade": unidade,
                "p_veiculo": veiculo,
                "p_usuario": usuario,
                "p_incluir_descricao": False,
                "p_limite": limite,
            },
        )

    def reservar_envio_email(
        self,
        *,
        solicitante: str,
        destinatario: str,
        tipo: str,
        formato: str,
        filtros: dict[str, Any],
        max_por_hora: int,
        max_por_usuario_hora: int | None = None,
    ) -> dict[str, Any]:
        res = _exec(
            lambda: self._c.rpc(
                "reservar_envio_email",
                {
                    "p_solicitante": solicitante,
                    "p_destinatario": destinatario,
                    "p_tipo": tipo,
                    "p_formato": formato,
                    "p_filtros": filtros,
                    "p_max_por_hora": max_por_hora,
                    "p_max_por_usuario_hora": max_por_usuario_hora,
                },
            ).execute()
        )
        if not isinstance(res.data, dict) or not res.data.get("id"):
            log.error("erro_banco resposta_invalida rpc=reservar_envio_email")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        # Chamadores/versões antigas sem "duplicado": tratado como envio novo.
        return {"id": str(res.data["id"]), "duplicado": res.data.get("duplicado") is True}

    def reaper_envios_email(self, minutos: int = 15) -> int:
        res = _exec(lambda: self._c.rpc("reaper_envios_email", {"p_minutos": minutos}).execute())
        if not isinstance(res.data, int) or isinstance(res.data, bool):
            log.error("erro_banco resposta_invalida rpc=reaper_envios_email")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return res.data

    def marcar_envio_email(
        self, envio_id: str, status: str, erro_codigo: str | None = None
    ) -> None:
        _exec(
            lambda: self._c.rpc(
                "marcar_envio_email",
                {"p_id": envio_id, "p_status": status, "p_erro_codigo": erro_codigo},
            ).execute()
        )

    # -- notificações -----------------------------------------------------------------------
    def _rpc_dict(self, nome: str, params: dict[str, Any], *, escrita: bool = False) -> Any:
        res = _exec(lambda: self._c.rpc(nome, params).execute(), repetir_lock=escrita)
        return res.data

    def listar_notificacoes(
        self, usuario: str, *, limite: int, offset: int, somente_nao_lidas: bool
    ) -> dict[str, Any]:
        dados = self._rpc_dict(
            "listar_notificacoes",
            {
                "p_usuario": usuario,
                "p_limite": limite,
                "p_offset": offset,
                "p_somente_nao_lidas": somente_nao_lidas,
            },
        )
        if not isinstance(dados, dict) or not isinstance(dados.get("itens"), list):
            log.error("erro_banco resposta_invalida rpc=listar_notificacoes")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return dados

    def contar_notificacoes_nao_lidas(self, usuario: str) -> int:
        dados = self._rpc_dict("contar_notificacoes_nao_lidas", {"p_usuario": usuario})
        return _inteiro_do_rpc(dados, "nao_lidas", "contar_notificacoes_nao_lidas")

    def versoes_atualizacao(self, usuario_id: str) -> dict[str, Any]:
        dados = self._rpc_dict("atualizacoes_versao", {"p_usuario": usuario_id})
        if not isinstance(dados, dict):
            log.error("erro_banco resposta_invalida rpc=atualizacoes_versao")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        # Banco anterior à migration das mensagens não devolve a chave: vale '0'.
        dados = {"mensagens": "0", **dados}
        chaves = ("requisicoes", "notificacoes", "veiculos", "configuracoes", "mensagens")
        for chave in chaves:
            if not isinstance(dados.get(chave), str):
                log.error("erro_banco resposta_invalida rpc=atualizacoes_versao")
                raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        usuarios = dados.get("usuarios")
        if usuarios is not None and not isinstance(usuarios, str):
            log.error("erro_banco resposta_invalida rpc=atualizacoes_versao")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        nao_lidas = _inteiro_do_rpc(dados, "nao_lidas", "atualizacoes_versao")
        return {
            **{k: dados[k] for k in chaves},
            "usuarios": usuarios,
            "nao_lidas": nao_lidas,
        }

    def marcar_notificacao_lida(self, usuario: str, notificacao_id: str) -> dict[str, Any]:
        dados = self._rpc_dict(
            "marcar_notificacao_lida",
            {"p_usuario": usuario, "p_id": notificacao_id},
            escrita=True,
        )
        if not isinstance(dados, dict) or not dados.get("id"):
            log.error("erro_banco resposta_invalida rpc=marcar_notificacao_lida")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return dados

    def marcar_todas_lidas(self, usuario: str) -> int:
        dados = self._rpc_dict("marcar_todas_lidas", {"p_usuario": usuario}, escrita=True)
        return _inteiro_do_rpc(dados, "marcadas", "marcar_todas_lidas")

    def registrar_notificacao_sistema(self, tipo: str, detalhe_codigo: str) -> int:
        dados = self._rpc_dict(
            "registrar_notificacao_sistema",
            {"p_tipo": tipo, "p_detalhe_codigo": detalhe_codigo},
            escrita=True,
        )
        return _inteiro_do_rpc(dados, "criadas", "registrar_notificacao_sistema")

    def reservar_emails_notificacao(self, limite: int) -> list[dict[str, Any]]:
        dados = self._rpc_dict("reservar_emails_notificacao", {"p_limite": limite}, escrita=True)
        if not isinstance(dados, list):
            log.error("erro_banco resposta_invalida rpc=reservar_emails_notificacao")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return [dict(item) for item in dados if isinstance(item, dict)]

    def marcar_email_notificacao(
        self, notificacao_id: str, status: str, erro_codigo: str | None = None
    ) -> None:
        self._rpc_dict(
            "marcar_email_notificacao",
            {"p_id": notificacao_id, "p_status": status, "p_erro_codigo": erro_codigo},
            escrita=True,
        )

    def purgar_notificacoes(self, dias: int = 90) -> int:
        dados = self._rpc_dict("purgar_notificacoes", {"p_dias": dias}, escrita=True)
        return int(dados) if isinstance(dados, int) and not isinstance(dados, bool) else 0

    # -- web push (RPCs só service_role; endpoint e chaves nunca vão a log) ---------------------
    def registrar_inscricao_push(
        self, usuario_id: str, endpoint: str, p256dh: str, auth: str
    ) -> None:
        self._rpc_dict(
            "registrar_inscricao_push",
            {"p_usuario": usuario_id, "p_endpoint": endpoint, "p_p256dh": p256dh, "p_auth": auth},
            escrita=True,
        )

    def revogar_inscricao_push(self, usuario_id: str, endpoint: str, logout: bool = False) -> int:
        dados = self._rpc_dict(
            "revogar_inscricao_push_logout" if logout else "revogar_inscricao_push",
            {"p_usuario": usuario_id, "p_endpoint": endpoint},
            escrita=True,
        )
        n = dados.get("revogadas") if isinstance(dados, dict) else None
        return n if isinstance(n, int) and not isinstance(n, bool) else 0

    def reativar_inscricao_push(self, usuario_id: str, endpoint: str) -> bool:
        dados = self._rpc_dict(
            "reativar_inscricao_push",
            {"p_usuario": usuario_id, "p_endpoint": endpoint},
            escrita=True,
        )
        return isinstance(dados, dict) and dados.get("reativada") is True

    def listar_inscricoes_push(self, usuario_id: str) -> list[dict[str, Any]]:
        dados = self._rpc_dict("listar_inscricoes_push", {"p_usuario": usuario_id})
        return [dict(i) for i in dados] if isinstance(dados, list) else []

    def marcar_resultado_inscricao_push(self, inscricao_id: str, ok: bool, expirada: bool) -> None:
        self._rpc_dict(
            "marcar_resultado_inscricao_push",
            {"p_id": inscricao_id, "p_ok": ok, "p_expirada": expirada},
            escrita=True,
        )

    def reservar_push_notificacao(self, limite: int) -> list[dict[str, Any]]:
        dados = self._rpc_dict("reservar_push_notificacao", {"p_limite": limite}, escrita=True)
        return [dict(i) for i in dados] if isinstance(dados, list) else []

    def marcar_push_notificacao(
        self, notificacao_id: str, status: str, codigo: str | None = None
    ) -> None:
        self._rpc_dict(
            "marcar_push_notificacao",
            {"p_id": notificacao_id, "p_status": status, "p_codigo": codigo},
            escrita=True,
        )

    def purgar_inscricoes_push(self) -> int:
        dados = self._rpc_dict("purgar_inscricoes_push", {}, escrita=True)
        return int(dados) if isinstance(dados, int) and not isinstance(dados, bool) else 0

    # -- passkeys / WebAuthn (credential_id, chave e desafio nunca vão a log) ------------------
    def criar_desafio_webauthn(self, usuario_id: str, tipo: str) -> tuple[str, str]:
        dados = self._rpc_dict(
            "criar_desafio_webauthn", {"p_usuario": usuario_id, "p_tipo": tipo}, escrita=True
        )
        linha = dados[0] if isinstance(dados, list) and dados else dados
        if (
            not isinstance(linha, dict)
            or not isinstance(linha.get("id"), str)
            or not isinstance(linha.get("desafio"), str)
        ):
            log.error("erro_banco resposta_invalida rpc=criar_desafio_webauthn")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return linha["id"], linha["desafio"]

    def consumir_desafio_webauthn(self, desafio_id: str, usuario_id: str, tipo: str) -> str | None:
        dados = self._rpc_dict(
            "consumir_desafio_webauthn",
            {"p_id": desafio_id, "p_usuario": usuario_id, "p_tipo": tipo},
            escrita=True,
        )
        return dados if isinstance(dados, str) and dados else None

    def registrar_credencial_webauthn(
        self,
        usuario_id: str,
        credential_id: str,
        chave_publica: str,
        contador: int,
        transportes: list[str] | None,
        apelido: str | None,
    ) -> str:
        dados = self._rpc_dict(
            "registrar_credencial_webauthn",
            {
                "p_usuario": usuario_id,
                "p_credential_id": credential_id,
                "p_chave_publica": chave_publica,
                "p_contador": contador,
                "p_transportes": transportes,
                "p_apelido": apelido,
            },
            escrita=True,
        )
        if not isinstance(dados, str) or not dados:
            log.error("erro_banco resposta_invalida rpc=registrar_credencial_webauthn")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return dados

    def credenciais_ativas_webauthn(self, usuario_id: str) -> list[dict[str, Any]]:
        dados = self._rpc_dict("credenciais_ativas_webauthn", {"p_usuario": usuario_id})
        return [dict(i) for i in dados if isinstance(i, dict)] if isinstance(dados, list) else []

    def buscar_credencial_webauthn(
        self, usuario_id: str, credential_id: str
    ) -> dict[str, Any] | None:
        dados = self._rpc_dict(
            "buscar_credencial_webauthn",
            {"p_usuario": usuario_id, "p_credential_id": credential_id},
        )
        linha = dados[0] if isinstance(dados, list) and dados else None
        return dict(linha) if isinstance(linha, dict) else None

    def atualizar_contador_webauthn(self, credencial_id: str, novo: int) -> bool:
        dados = self._rpc_dict(
            "atualizar_contador_webauthn", {"p_id": credencial_id, "p_novo": novo}, escrita=True
        )
        return dados is True

    def revogar_credencial_webauthn(self, usuario_id: str, credencial_id: str) -> bool:
        dados = self._rpc_dict(
            "revogar_credencial_webauthn",
            {"p_usuario": usuario_id, "p_id": credencial_id},
            escrita=True,
        )
        return dados is True

    def registrar_reautenticacao_webauthn(self, usuario_id: str, sessao: str) -> str:
        dados = self._rpc_dict(
            "registrar_reautenticacao_webauthn",
            {"p_usuario": usuario_id, "p_sessao": sessao},
            escrita=True,
        )
        if not isinstance(dados, str) or not dados:
            log.error("erro_banco resposta_invalida rpc=registrar_reautenticacao_webauthn")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return dados

    def reautenticacao_valida_webauthn(self, usuario_id: str, sessao: str) -> bool:
        dados = self._rpc_dict(
            "reautenticacao_valida_webauthn", {"p_usuario": usuario_id, "p_sessao": sessao}
        )
        return dados is True

    def registrar_evento_webauthn(self, usuario_id: str, evento: str, codigo: str) -> None:
        self._rpc_dict(
            "registrar_evento_webauthn",
            {"p_usuario": usuario_id, "p_evento": evento, "p_codigo": codigo},
            escrita=True,
        )

    def purgar_webauthn(self) -> int:
        dados = self._rpc_dict("purgar_webauthn", {}, escrita=True)
        return int(dados) if isinstance(dados, int) and not isinstance(dados, bool) else 0

    def obter_envio_email(self, envio_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("envios_email")
            .select("id,solicitado_por,status,erro_codigo")
            .eq("id", envio_id)
            .limit(1)
            .execute()
        )
        return dict(res.data[0]) if res.data else None

    def registrar_auditoria_relatorio(
        self,
        *,
        acao: str,
        registro_id: str | None,
        ator_id: str,
        detalhes: dict[str, Any],
    ) -> None:
        """`relatorio_gerado` (tabela relatorios) ou `relatorio_enviado` (envios_email). O banco
        recusa chaves fora da lista e qualquer '@' em `detalhes`."""
        tabela = "relatorios" if acao == "relatorio_gerado" else "envios_email"
        _exec(
            lambda: self._c.rpc(
                "registrar_auditoria",
                {
                    "p_tabela": tabela,
                    "p_registro_id": registro_id,
                    "p_acao": acao,
                    "p_ator_id": ator_id,
                    "p_detalhes": detalhes,
                },
            ).execute()
        )

    # -- checklist (migrations 19 a 22) ---------------------------------------------------
    def momentos_checklist(self, requisicao_ids: set[str]) -> dict[str, set[str]]:
        if not requisicao_ids:
            return {}
        res = _exec(
            lambda: self._c.table("checklists")
            .select("requisicao_id,momento")
            .in_("requisicao_id", sorted(requisicao_ids))
            .execute()
        )
        saida: dict[str, set[str]] = {}
        for r in res.data:
            saida.setdefault(r["requisicao_id"], set()).add(r["momento"])
        return saida

    def obter_checklists(self, requisicao_id: str) -> list[dict[str, Any]]:
        res = _exec(
            lambda: self._c.table("checklists")
            .select(COLUNAS_CHECKLIST)
            .eq("requisicao_id", requisicao_id)
            .order("registrado_em")
            .execute()
        )
        fotos = _exec(
            lambda: self._c.table("checklist_fotos")
            .select(COLUNAS_CHECKLIST_FOTO)
            .eq("requisicao_id", requisicao_id)
            .order("posicao")
            .execute()
        )
        return [
            {**c, "fotos": [f for f in fotos.data if f["momento"] == c["momento"]]}
            for c in res.data
        ]

    def registrar_checklist(
        self,
        *,
        requisicao_id: str,
        momento: str,
        combustivel: str,
        avarias: bool,
        descricao_avarias: str | None,
        registrado_por: str,
        fotos: list[dict[str, Any]],
    ) -> str:
        params = {
            "p_requisicao_id": requisicao_id,
            "p_momento": momento,
            "p_combustivel": combustivel,
            "p_avarias": avarias,
            "p_descricao_avarias": descricao_avarias,
            "p_registrado_por": registrado_por,
            "p_fotos": fotos,
        }
        res = _exec(lambda: self._c.rpc("registrar_checklist", params).execute(), repetir_lock=True)
        return str(res.data)

    def transicionar(
        self, requisicao_id: str, status_atual: str, campos: dict[str, Any]
    ) -> Requisicao | None:
        res = _exec(
            lambda: self._c.table("requisicoes")
            .update(campos)
            .eq("id", requisicao_id)
            .eq("status", status_atual)
            .execute(),
            repetir_lock=True,
        )
        return filtrar_colunas(res.data[0]) if res.data else None

    def atribuir_motorista(
        self,
        requisicao_id: str,
        motorista_id: str | None,
        status_permitidos: list[str],
        *,
        ator_id: str,
        anterior: Any = ...,
    ) -> Requisicao | None:
        """`anterior`: motorista lido antes (None = sem motorista); o UPDATE só casa se o
        motorista atual for ele. Omitido (Ellipsis): sem a condição. O serviço sempre passa."""

        # `motorista_alterado_por` viaja no MESMO UPDATE: o trigger valida o ator e o zera.
        # Condicionado ao motorista lido (`anterior`): numa designação simultânea, quem perdeu
        # não casa linha (None -> 409) e o tipo designado/trocado/removido nunca sai errado.
        def _executar() -> Any:
            q = (
                self._c.table("requisicoes")
                .update({"motorista_id": motorista_id, "motorista_alterado_por": ator_id})
                .eq("id", requisicao_id)
                .in_("status", status_permitidos)
            )
            if anterior is None:
                q = q.is_("motorista_id", "null")
            elif anterior is not ...:
                q = q.eq("motorista_id", anterior)
            return q.execute()

        res = _exec(_executar, repetir_lock=True)
        return filtrar_colunas(res.data[0]) if res.data else None

    def registrar_transicao_motorista(
        self,
        *,
        requisicao_id: str,
        momento: str,
        ator_id: str,
        latitude: float | None,
        longitude: float | None,
        precisao_m: float | None,
        km_saida: int | None,
        km_chegada: int | None,
    ) -> dict[str, Any]:
        params = {
            "p_requisicao_id": requisicao_id,
            "p_momento": momento,
            "p_ator": ator_id,
            "p_latitude": latitude,
            "p_longitude": longitude,
            "p_precisao_m": precisao_m,
            "p_km_saida": km_saida,
            "p_km_chegada": km_chegada,
        }
        # Corpo da chamada nunca é logado; erros do banco são traduzidos sem ecoar valores.
        res = _exec(
            lambda: self._c.rpc("registrar_transicao_motorista", params).execute(),
            repetir_lock=True,
        )
        if not isinstance(res.data, dict) or "status" not in res.data:
            log.error("erro_banco resposta_invalida rpc=registrar_transicao_motorista")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return {
            "status": str(res.data["status"]),
            "localizacao_gravada": bool(res.data.get("localizacao_gravada")),
        }

    def listar_localizacoes(self, requisicao_id: str) -> list[dict[str, Any]]:
        res = _exec(
            lambda: self._c.table("localizacoes_viagem")
            .select(COLUNAS_LOCALIZACAO)
            .eq("requisicao_id", requisicao_id)
            .order("registrado_em")
            .execute()
        )
        return [_so(r, _SET_LOCALIZACAO) for r in res.data]

    # -- administração (contrato em base.py) ---------------------------------------------
    @staticmethod
    def _filtrar_perfis(
        q: Any, role: str | None, ativo: bool | None, busca: str | None, ids_email: frozenset[str]
    ) -> Any:
        if role is not None:
            q = q.eq("role", role)
        if ativo is not None:
            q = q.eq("ativo", ativo)
        if busca:
            # `busca` já foi validada (sem , ( ) " \ * %), então não altera a sintaxe do filtro;
            # os ids vêm do Auth (UUIDs). O resto do valor é dado, nunca SQL.
            partes = [f"nome.ilike.*{busca}*"]
            if ids_email:
                partes.append("id.in.(" + ",".join(sorted(ids_email)) + ")")
            q = q.or_(",".join(partes))
        return q

    def listar_perfis(
        self,
        *,
        role: str | None,
        ativo: bool | None,
        busca: str | None = None,
        ids_email: frozenset[str] = frozenset(),
        limite: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        def consulta() -> Any:
            q = self._filtrar_perfis(
                self._c.table("perfis").select(COLUNAS_PERFIL_ADMIN),
                role,
                ativo,
                busca,
                ids_email,
            )
            return q.order("nome").order("id").range(offset, offset + limite - 1).execute()

        return [_so(r, _SET_PERFIL) for r in _exec(consulta).data]

    def contar_perfis(
        self,
        *,
        role: str | None,
        ativo: bool | None,
        busca: str | None = None,
        ids_email: frozenset[str] = frozenset(),
    ) -> int:
        def consulta() -> Any:
            q = self._c.table("perfis").select("id", count="exact").limit(1)  # type: ignore[arg-type]
            return self._filtrar_perfis(q, role, ativo, busca, ids_email).execute()

        return int(_exec(consulta).count or 0)

    def obter_perfil_admin(self, usuario_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("perfis")
            .select(COLUNAS_PERFIL_ADMIN)
            .eq("id", usuario_id)
            .limit(1)
            .execute()
        )
        return _so(res.data[0], _SET_PERFIL) if res.data else None

    def contar_admins_ativos(self) -> int:
        res = _exec(
            lambda: self._c.table("perfis")
            .select("id", count="exact")  # type: ignore[arg-type]
            .eq("role", "admin")
            .eq("ativo", True)
            .limit(1)
            .execute()
        )
        return int(res.count or 0)

    def atualizar_perfil(
        self, usuario_id: str, campos: dict[str, Any], *, ator_id: str
    ) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("perfis")
            .update({**campos, "alterado_por": ator_id})
            .eq("id", usuario_id)
            .execute(),
            repetir_lock=True,
            admin=True,
        )
        return _so(res.data[0], _SET_PERFIL) if res.data else None

    def inserir_convite(self, dados: dict[str, Any]) -> dict[str, Any]:
        res = _exec(
            lambda: self._c.table("convites").insert(dados).execute(), repetir_lock=True, admin=True
        )
        return _so(res.data[0], _SET_CONVITE)  # nunca devolve token_hash

    def obter_convite(self, convite_id: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("convites")
            .select(COLUNAS_CONVITE)
            .eq("id", convite_id)
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    def obter_convite_aberto_por_email(self, email: str) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("convites")
            .select(COLUNAS_CONVITE)
            .eq("email", email)
            .is_("usado_em", "null")
            .is_("revogado_em", "null")
            .limit(1)
            .execute()
        )
        return res.data[0] if res.data else None

    @staticmethod
    def _filtrar_estado(q: Any, estado: str | None, agora: str) -> Any:
        if estado in {"aberto", "expirado"}:
            q = q.is_("usado_em", "null").is_("revogado_em", "null")
            q = q.gt("expira_em", agora) if estado == "aberto" else q.lte("expira_em", agora)
        elif estado == "usado":
            q = q.not_.is_("usado_em", "null")
        elif estado == "revogado":
            q = q.not_.is_("revogado_em", "null")
        return q

    def listar_convites(
        self, *, estado: str | None, agora: str, limite: int, offset: int
    ) -> list[dict[str, Any]]:
        def consulta() -> Any:
            q = self._filtrar_estado(
                self._c.table("convites").select(COLUNAS_CONVITE), estado, agora
            )
            return q.order("criado_em", desc=True).range(offset, offset + limite - 1).execute()

        return list(_exec(consulta).data)

    def contar_convites(self, *, estado: str | None, agora: str) -> int:
        def consulta() -> Any:
            q = self._c.table("convites").select("id", count="exact").limit(1)  # type: ignore[arg-type]
            return self._filtrar_estado(q, estado, agora).execute()

        return int(_exec(consulta).count or 0)

    def revogar_convite(self, convite_id: str, *, ator_id: str) -> dict[str, Any] | None:
        # revogado_em é sobrescrito pelo trigger com now(); o CHECK de par exige ambos não nulos.
        agora = datetime.now(UTC).isoformat()
        res = _exec(
            lambda: self._c.table("convites")
            .update({"revogado_por": ator_id, "revogado_em": agora})
            .eq("id", convite_id)
            .is_("usado_em", "null")
            .is_("revogado_em", "null")
            .execute(),
            repetir_lock=True,
            admin=True,
        )
        return _so(res.data[0], _SET_CONVITE) if res.data else None

    def reenviar_convite(
        self, convite_id: str, *, ator_id: str, token_hash: str, expira_em: str
    ) -> dict[str, Any]:
        res = _exec(
            lambda: self._c.rpc(
                "reenviar_convite",
                {
                    "p_convite_id": convite_id,
                    "p_ator": ator_id,
                    "p_token_hash": token_hash,
                    "p_expira_em": expira_em,
                },
            ).execute(),
            repetir_lock=True,
            admin=True,
        )
        if not isinstance(res.data, dict) or not res.data.get("id"):
            log.error("erro_banco resposta_invalida rpc=reenviar_convite")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return _so(res.data, _SET_CONVITE)  # nunca devolve token_hash

    def consumir_convite(self, token_hash: str, usuario_id: str, nome: str) -> Perfil:
        res = _exec(
            lambda: self._c.rpc(
                "consumir_convite",
                {"p_token_hash": token_hash, "p_usuario_id": usuario_id, "p_nome": nome},
            ).execute(),
            repetir_lock=True,
        )
        r = res.data[0] if isinstance(res.data, list) else res.data
        return Perfil(r["id"], r["nome"], r["unidade"], r["role"], bool(r["ativo"]))

    def listar_veiculos_admin(self, *, ativo: bool | None) -> list[dict[str, Any]]:
        def consulta() -> Any:
            q = self._c.table("veiculos").select(COLUNAS_VEICULO_ADMIN)
            if ativo is not None:
                q = q.eq("ativo", ativo)
            return q.order("descricao").order("id").execute()

        return [_so(r, _SET_VEICULO) for r in _exec(consulta).data]

    def inserir_veiculo(self, dados: dict[str, Any], *, ator_id: str) -> dict[str, Any]:
        res = _exec(
            lambda: self._c.table("veiculos").insert({**dados, "alterado_por": ator_id}).execute(),
            repetir_lock=True,
            admin=True,
        )
        return _so(res.data[0], _SET_VEICULO)

    def atualizar_veiculo(
        self, veiculo_id: str, campos: dict[str, Any], *, ator_id: str
    ) -> dict[str, Any] | None:
        res = _exec(
            lambda: self._c.table("veiculos")
            .update({**campos, "alterado_por": ator_id})
            .eq("id", veiculo_id)
            .execute(),
            repetir_lock=True,
            admin=True,
        )
        return _so(res.data[0], _SET_VEICULO) if res.data else None

    def rotacionar_codigo_veiculo(self, veiculo_id: str, *, ator_id: str) -> str | None:
        res = _exec(
            lambda: self._c.rpc(
                "rotacionar_codigo_veiculo", {"p_veiculo": veiculo_id, "p_ator": ator_id}
            ).execute(),
            repetir_lock=True,
            admin=True,
        )
        dado = res.data[0] if isinstance(res.data, list) and res.data else res.data
        if isinstance(dado, dict):  # RPC que devolve linha: {"rotacionar_codigo_veiculo": "..."}
            dado = next(iter(dado.values()), None)
        return dado if isinstance(dado, str) and dado else None

    def atualizar_configuracoes(self, campos: dict[str, bool], *, ator_id: str) -> Configuracoes:
        res = _exec(
            lambda: self._c.table("configuracoes")
            .update({**campos, "alterado_por": ator_id})
            .eq("id", True)
            .execute(),
            repetir_lock=True,
            admin=True,
        )
        if not res.data:
            raise ErroInterno("Configurações indisponíveis. Tente novamente.")
        return _configuracoes(res.data[0])

    def registrar_auditoria(
        self,
        *,
        tabela: str,
        registro_id: str | None,
        ator_id: str,
        detalhes: dict[str, Any],
        acao: str = "acao_administrativa",
    ) -> None:
        _exec(
            lambda: self._c.rpc(
                "registrar_auditoria",
                {
                    "p_tabela": tabela,
                    "p_registro_id": registro_id,
                    "p_acao": acao,
                    "p_ator_id": ator_id,
                    "p_detalhes": detalhes,
                },
            ).execute(),
            repetir_lock=True,
            admin=True,
        )

    # -- exportar/importar dados (admin). A RPC importar_dados é atômica (transação única) ------
    def exportar_dados(self, *, admin_id: str) -> dict[str, Any]:
        """RPC `exportar_dados(p_admin)`: {tabelas, contagens} num único snapshot. A auditoria
        `dados_exportados` (só contagens) sai na MESMA transação: sem trilha, sem dados."""
        res = _exec(
            lambda: self._c.rpc("exportar_dados", {"p_admin": admin_id}).execute(),
            admin=True,
        )
        if not isinstance(res.data, dict) or not isinstance(res.data.get("tabelas"), dict):
            log.error("erro_banco resposta_exportar_dados_invalida")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return res.data

    def importar_dados(
        self, payload: dict[str, Any], *, admin_id: str, confirmar: bool
    ) -> dict[str, Any]:
        """RPC `importar_dados(p_payload, p_admin, p_confirmar)`: prévia (não grava) ou mescla
        atômica; `payload` é o envelope {versao, tabelas}. Devolve {resumo, erros, erros_total,
        aplicado, politica_conflito}; havendo erro, nada é gravado. Audita `dados_importados`
        na própria transação."""
        res = _exec(
            lambda: self._c.rpc(
                "importar_dados",
                {"p_payload": payload, "p_admin": admin_id, "p_confirmar": confirmar},
            ).execute(),
            repetir_lock=True,
            admin=True,
        )
        if not isinstance(res.data, dict):
            log.error("erro_banco resposta_importar_dados_invalida")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return res.data

    # -- histórico de acessos --------------------------------------------------------------
    def registrar_acesso_login(
        self,
        *,
        usuario_id: str,
        session_id: str,
        ocorrido_em: str,
        metodo: str | None,
        aal: str | None,
        ip_mascarado: str | None,
        ua_familia: str | None,
    ) -> bool:
        try:
            res = self._c.rpc(
                "registrar_acesso_login",
                {
                    "p_usuario": usuario_id,
                    "p_session": session_id,
                    "p_ocorrido_em": ocorrido_em,
                    "p_metodo": metodo,
                    "p_aal": aal,
                    "p_ip": ip_mascarado,
                    "p_ua": ua_familia,
                },
            ).execute()
        except APIError as e:
            # Só o código: a mensagem/detalhe do banco pode repetir dado pessoal.
            raise FalhaRegistroAcesso(str(getattr(e, "code", "") or "desconhecido")[:16]) from None
        except Exception as e:  # rede, timeout etc.
            raise FalhaRegistroAcesso(type(e).__name__) from None
        return res.data is True

    def listar_acessos_login(
        self,
        *,
        usuario_id: str | None,
        de: str | None,
        ate: str | None,
        limite: int,
        offset: int,
    ) -> dict[str, Any]:
        res = _exec(
            lambda: self._c.rpc(
                "listar_acessos_login",
                {
                    "p_usuario": usuario_id,
                    "p_de": de,
                    "p_ate": ate,
                    "p_limite": limite,
                    "p_offset": offset,
                },
            ).execute(),
            admin=True,
        )
        dados = res.data
        if not isinstance(dados, dict) or not isinstance(dados.get("itens"), list):
            log.error("erro_banco resposta_acessos_invalida")
            raise ErroInterno("Serviço de dados indisponível. Tente novamente.")
        return {
            "total": int(dados.get("total") or 0),
            "limite": int(dados.get("limite") or limite),
            "offset": int(dados.get("offset") or 0),
            # Lista fechada: nada além disso (nem session_id) sai do repositório.
            "itens": [_so(i, _SET_ACESSO) for i in dados["itens"] if isinstance(i, dict)],
        }

    def ultimo_acesso_por_usuario(self, usuario_ids: list[str]) -> dict[str, str]:
        if not usuario_ids:
            return {}
        res = _exec(
            lambda: self._c.rpc("ultimo_acesso_por_usuario", {"p_usuarios": usuario_ids}).execute(),
            admin=True,
        )
        linhas = res.data if isinstance(res.data, list) else []
        return {
            str(r["usuario_id"]): str(r["ultimo_acesso_em"])
            for r in linhas
            if isinstance(r, dict) and r.get("usuario_id") and r.get("ultimo_acesso_em")
        }

    # -- foto de perfil (migrations 25a e 25c) ------------------------------------------------
    @staticmethod
    def _caminho_anterior(data: Any) -> str | None:
        """RPCs `returns table (id_anterior, caminho_anterior)`: lista de 1 linha (NULLs = nada)."""
        linha = data[0] if isinstance(data, list) and data else data
        if not isinstance(linha, dict):
            return None
        caminho = linha.get("caminho_anterior")
        return str(caminho) if caminho else None

    def trocar_foto_perfil(
        self, *, usuario_id: str, foto_id: str, mime: str, tamanho: int
    ) -> str | None:
        params = {"p_usuario": usuario_id, "p_id": foto_id, "p_mime": mime, "p_tamanho": tamanho}
        res = _exec(lambda: self._c.rpc("trocar_foto_perfil", params).execute(), repetir_lock=True)
        return self._caminho_anterior(res.data)

    def trocar_foto_perfil_por(
        self, *, usuario_id: str, ator_id: str, foto_id: str, mime: str, tamanho: int
    ) -> str | None:
        params = {
            "p_usuario": usuario_id,
            "p_ator": ator_id,
            "p_foto": foto_id,
            "p_mime": mime,
            "p_tamanho": tamanho,
        }
        res = _exec(
            lambda: self._c.rpc("trocar_foto_perfil_por", params).execute(),
            repetir_lock=True,
            admin=ator_id != usuario_id,
        )
        # Esta RPC devolve `text` (o caminho anterior), não uma tabela como as demais.
        return res.data if isinstance(res.data, str) and res.data else None

    def remover_foto_perfil_por(self, *, usuario_id: str, ator_id: str) -> str | None:
        params = {"p_usuario": usuario_id, "p_ator": ator_id}
        res = _exec(
            lambda: self._c.rpc("remover_foto_perfil_por", params).execute(),
            repetir_lock=True,
            admin=ator_id != usuario_id,
        )
        return self._caminho_anterior(res.data)

    def fotos_ativas(self, usuario_ids: list[str]) -> dict[str, str]:
        saida: dict[str, str] = {}
        for i in range(0, len(usuario_ids), LOTE_IN):  # URL curta: ids em blocos
            bloco = usuario_ids[i : i + LOTE_IN]
            res = _exec(
                lambda b=bloco: self._c.table("perfil_fotos")  # type: ignore[misc]
                .select("usuario_id,caminho")
                .in_("usuario_id", b)
                .is_("removida_em", "null")
                .execute()
            )
            saida.update({str(r["usuario_id"]): str(r["caminho"]) for r in res.data})
        return saida

    def ids_ativos(self, usuario_ids: list[str]) -> set[str]:
        saida: set[str] = set()
        for i in range(0, len(usuario_ids), LOTE_IN):
            bloco = usuario_ids[i : i + LOTE_IN]
            res = _exec(
                lambda b=bloco: self._c.table("perfis")  # type: ignore[misc]
                .select("id")
                .in_("id", b)
                .eq("ativo", True)
                .execute()
            )
            saida.update(str(r["id"]) for r in res.data)
        return saida
