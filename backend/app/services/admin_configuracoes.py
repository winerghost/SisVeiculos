"""Configurações: flags dos recursos opcionais (somente admin).

Fonte da verdade é a tabela `configuracoes`; a auditoria (`configuracao_alterada`, uma linha por
recurso) sai do trigger do banco quando `alterado_por` é o admin. Desligar nunca apaga dados:
aqui só se gravam flags. Quem aplica cada flag (km, checklist etc.) é o serviço de requisições.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.errors import DependenciaRecurso, SemPermissao
from app.modelos import Configuracoes, Perfil
from app.repositorios.base import Repositorio
from app.services.admin_usuarios import exigir_admin
from app.services.validacao_admin import validar_recursos

# chave -> (rótulo, descrição, recursos de que depende)
CATALOGO: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "quilometragem": (
        "Quilometragem",
        "Exige km de saída e de chegada; o km de chegada não pode ser menor que o de saída.",
        (),
    ),
    "abastecimento_manutencao": (
        "Abastecimento e manutenção",
        "Registra abastecimentos e manutenções por veículo, com alerta de revisão por km.",
        ("quilometragem",),
    ),
    "checklist": (
        "Checklist",
        "Torna obrigatório o checklist na saída e na chegada (avarias, combustível, fotos).",
        (),
    ),
    "mfa": (
        "Verificação em duas etapas (MFA)",
        "Exige segundo fator (TOTP) no login de administradores e autorizadores.",
        (),
    ),
    "relatorio_email": (
        "Relatórios por e-mail",
        "Permite enviar relatórios (CSV ou XLSX) por e-mail. Exige o servidor de e-mail "
        "configurado no ambiente do sistema.",
        (),
    ),
    "relatorio_whatsapp": (
        "Relatórios por WhatsApp",
        "Permite compartilhar o arquivo do relatório pelo WhatsApp (pelo próprio aparelho).",
        (),
    ),
    "notificacao_email_criticos": (
        "E-mail para notificações críticas",
        "Envia um aviso genérico por e-mail quando houver uma notificação crítica (sem dados da "
        "requisição). Exige o servidor de e-mail configurado no ambiente do sistema.",
        (),
    ),
    "motorista": (
        "Perfil Motorista",
        "Permite atribuir um motorista à viagem autorizada. O motorista vê apenas as viagens "
        "atribuídas a ele.",
        (),
    ),
    "motorista_registra": (
        "Motorista registra saída e chegada",
        "O motorista passa a registrar a saída e a chegada das próprias viagens (o checklist "
        'continua obrigatório quando ligado; o km depende de "KM pelo motorista").',
        ("motorista",),
    ),
    "motorista_localizacao": (
        "Localização do motorista",
        "O motorista só registra saída e chegada informando a localização (latitude e "
        "longitude); sem ela o registro é bloqueado. No sistema, só administradores consultam as "
        "coordenadas; elas também são enviadas ao n8n e entram na exportação de dados.",
        ("motorista_registra",),
    ),
    "vigilante_km": (
        "KM pelo vigilante",
        "O vigilante informa o km de saída ao registrar a saída e o km de chegada ao registrar "
        "a chegada. Desligado, o vigilante registra sem informar km.",
        ("quilometragem",),
    ),
    "autorizador_decide_propria": (
        "Autorizador decide a própria requisição",
        "Permite que autorizadores e administradores autorizem ou neguem as requisições que "
        "eles mesmos criaram. Desligado, outra pessoa precisa decidir.",
        (),
    ),
    "autorizador_km": (
        "KM pelo autorizador",
        "Autorizadores e administradores informam o km de saída e o de chegada ao registrar a "
        "saída e a chegada. Desligado, registram sem informar km.",
        ("quilometragem",),
    ),
    "motorista_km": (
        "KM pelo motorista",
        "O motorista informa o km de saída ao registrar a saída e o km de chegada ao registrar "
        "a chegada. Desligado, o motorista registra sem informar km.",
        ("quilometragem", "motorista_registra"),
    ),
    "notificacao_push": (
        "Notificações push",
        "Envia avisos genéricos ao aparelho dos usuários que ativarem as notificações (sem dados "
        "da requisição). Exige HTTPS e as chaves VAPID configuradas no servidor.",
        (),
    ),
    "indicador_conectividade": (
        "Indicador de conectividade",
        "Mostra um aviso quando o aparelho estiver sem internet ou quando o servidor do sistema "
        "estiver indisponível. É apenas informativo: não grava nada offline.",
        (),
    ),
    "feedback_tatil": (
        "Feedback tátil (vibração)",
        "Vibra o aparelho de forma curta em confirmações, saída, chegada e erros importantes. "
        "Funciona só em aparelhos compatíveis e complementa o aviso visual.",
        (),
    ),
    "leitor_qr_veiculos": (
        "Leitor de QR Code dos veículos",
        "Permite identificar um veículo lendo o QR Code dele com a câmera. O QR só identifica o "
        "veículo e não autoriza nada: as permissões continuam sendo as do usuário.",
        (),
    ),
    "voz_campos": (
        "Ditado por voz",
        "Permite ditar por voz campos de texto (observações e avarias). Atenção: o reconhecimento "
        "de voz pode usar o serviço de voz do navegador ou do fornecedor dele, que pode processar "
        "o áudio fora da AGU. Exige aprovação da política de segurança da AGU antes de ligar.",
        (),
    ),
    "passkeys": (
        "Passkeys (WebAuthn)",
        "Permite cadastrar passkeys para reautenticação e como fator adicional em ações "
        "sensíveis. O login por e-mail e senha continua funcionando normalmente.",
        (),
    ),
    "compartilhar_imagem": (
        "Compartilhar requisição como imagem",
        "Permite gerar, no próprio aparelho, uma imagem da requisição para compartilhar ou baixar. "
        "A imagem não leva fotos, e-mail, telefone, checklist nem localização; a observação só "
        "entra se o usuário marcar. Depois de compartilhada, a imagem sai do controle do sistema.",
        (),
    ),
    "trajeto_mapa": (
        "Trajeto no mapa",
        "O solicitante escolhe origem e destino no mapa e o trajeto é preenchido sozinho, com "
        "distância e tempo estimados. Desligado, volta o campo de texto. As buscas e rotas "
        "passam pelo servidor do sistema, sem nome nem número da requisição, e são enviadas ao "
        "OpenRouteService (HeiGIT); o aparelho carrega o mapa de fundo do OpenFreeMap, que "
        "recebe o IP e a área vista. Ligue somente após a aprovação da política de segurança "
        "da AGU.",
        (),
    ),
    "chegada_prevista": (
        "Chegada prevista",
        "Informa a hora prevista de chegada ao destino: a saída mais o tempo estimado da rota. "
        "É só informativa: o veículo continua liberado apenas no registro da chegada, na volta. "
        "Requisições sem trajeto no mapa ficam sem previsão.",
        ("trajeto_mapa",),
    ),
    "avaliacao_viagem": (
        "Avaliação da viagem",
        "Quem solicitou avalia a viagem concluída (nota de 1 a 5 e comentário opcional), uma vez "
        "e em até 7 dias. Autorizadores e administradores veem a avaliação; o motorista da "
        "viagem não. A nota não é enviada à automação de avisos (n8n).",
        (),
    ),
    "comunicacao_requisicao": (
        "Mensagens na requisição",
        "Quem solicitou, a equipe e o motorista designado trocam mensagens dentro da requisição "
        "enquanto ela está em aberto. Não há edição nem exclusão; o administrador pode ocultar "
        "uma mensagem. O texto não vai à automação de avisos (n8n) nem às notificações.",
        (),
    ),
}
ROTULOS_RECURSOS = {k: v[0] for k, v in CATALOGO.items()}

MSG_MFA_SEM_SEGUNDO_FATOR = (
    "Para ligar a verificação em duas etapas, entre antes com o segundo fator (TOTP): "
    "caso contrário você perderia o próprio acesso."
)
MSG_MAPA_SEM_CHAVE = (
    "Para ligar o trajeto no mapa, configure antes a chave do provedor de mapas no servidor."
)


def _dependencias_violadas(estado: dict[str, bool]) -> list[str]:
    msgs = []
    for chave, (_, _, exige) in CATALOGO.items():
        if estado[chave]:
            for dep in exige:
                if not estado[dep]:
                    msgs.append(
                        f"'{ROTULOS_RECURSOS[chave]}' exige '{ROTULOS_RECURSOS[dep]}' ligado."
                    )
    return msgs


class ServicoConfiguracoes:
    def __init__(
        self,
        repo: Repositorio,
        *,
        mapa_configurado: bool = False,
        ao_desligar_mapa: Callable[[], None] | None = None,
    ) -> None:
        self._repo = repo
        self._mapa_configurado = mapa_configurado
        self._ao_desligar_mapa = ao_desligar_mapa

    def apresentar(self, cfg: Configuracoes, *, segundo_fator: bool) -> dict[str, Any]:
        estado = cfg.como_dict()
        itens = []
        for chave, (rotulo, descricao, exige) in CATALOGO.items():
            ligado = estado[chave]
            motivo: str | None = None
            if ligado:
                dependentes = [
                    ROTULOS_RECURSOS[o]
                    for o, (_, _, ex) in CATALOGO.items()
                    if chave in ex and estado[o]
                ]
                if dependentes:
                    motivo = "Desligue antes: " + ", ".join(dependentes) + "."
                acoes = [] if motivo else ["desligar"]
            else:
                faltando = [ROTULOS_RECURSOS[d] for d in exige if not estado[d]]
                if faltando:
                    motivo = "Ligue antes: " + ", ".join(faltando) + "."
                elif chave == "mfa" and not segundo_fator:
                    motivo = MSG_MFA_SEM_SEGUNDO_FATOR
                elif chave == "trajeto_mapa" and not self._mapa_configurado:
                    motivo = MSG_MAPA_SEM_CHAVE
                acoes = [] if motivo else ["ligar"]
            itens.append(
                {
                    "chave": chave,
                    "rotulo": rotulo,
                    "descricao": descricao,
                    "habilitado": ligado,
                    "exige": list(exige),
                    "motivo_indisponibilidade": motivo,
                    "acoes_permitidas": acoes,
                }
            )
        return {"recursos": estado, "itens": itens, "acoes_permitidas": ["editar"]}

    def obter(self, admin: Perfil, *, segundo_fator: bool) -> dict[str, Any]:
        exigir_admin(admin)
        return self.apresentar(self._repo.ler_configuracoes(), segundo_fator=segundo_fator)

    def atualizar(self, admin: Perfil, corpo: Any, *, segundo_fator: bool) -> dict[str, Any]:
        """Aceita um subconjunto dos flags (os não informados ficam como estão)."""
        exigir_admin(admin)
        pedido = validar_recursos(corpo)
        atual = self._repo.ler_configuracoes()
        novo = {**atual.como_dict(), **pedido}
        violadas = _dependencias_violadas(novo)
        if violadas:
            raise DependenciaRecurso(" ".join(violadas))
        mudou = {k: v for k, v in pedido.items() if atual.como_dict()[k] != v}
        if mudou.get("mfa") and not segundo_fator:
            raise SemPermissao(MSG_MFA_SEM_SEGUNDO_FATOR, codigo="mfa_requerido")
        if mudou.get("trajeto_mapa") and not self._mapa_configurado:
            raise DependenciaRecurso(MSG_MAPA_SEM_CHAVE, codigo="mapa_nao_configurado")
        if not mudou:
            return self.apresentar(atual, segundo_fator=segundo_fator)
        gravado = self._repo.atualizar_configuracoes(mudou, ator_id=admin.id)
        if mudou.get("trajeto_mapa") is False and self._ao_desligar_mapa is not None:
            self._ao_desligar_mapa()  # texto buscado e coordenadas saem da memória
        return self.apresentar(gravado, segundo_fator=segundo_fator)
