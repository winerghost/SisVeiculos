"""Recurso opcional `trajeto_mapa`: a flag (os endpoints do mapa estão em test_mapa_api.py; a
criação, o detalhe e o webhook, em test_trajeto_mapa_requisicao.py).

Desligada por padrão, sem dependências e fora da exportação/importação. Só o admin liga/desliga,
com auditoria, e ligar exige a chave do provedor no servidor.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import MagicMock

import pytest

from app.mapa.central import CentralMapa
from app.modelos import Configuracoes
from app.repositorios.supabase_repo import SupabaseRepositorio
from app.services.admin_configuracoes import CATALOGO, MSG_MAPA_SEM_CHAVE
from tests.fakes_mapa import ProvedorMapaFalso
from tests.test_requisicoes import criar

FLAG = "trajeto_mapa"
URL = "/api/admin/configuracoes"
DESCRICAO = (
    "O solicitante escolhe origem e destino no mapa e o trajeto é preenchido sozinho, com "
    "distância e tempo estimados. Desligado, volta o campo de texto. As buscas e rotas passam "
    "pelo servidor do sistema, sem nome nem número da requisição, e são enviadas ao "
    "OpenRouteService (HeiGIT); o aparelho carrega o mapa de fundo do OpenFreeMap, que recebe o "
    "IP e a área vista. Ligue somente após a aprovação da política de segurança da AGU."
)


@pytest.fixture
def com_chave(app) -> None:  # type: ignore[no-untyped-def]
    """Servidor com provedor de mapa configurado."""
    app.extensions["sisveiculos"].mapa = CentralMapa(ProvedorMapaFalso())


# ------------------------------------------------------------------ padrão e catálogo
def test_padrao_desligado() -> None:
    assert Configuracoes().trajeto_mapa is False
    assert Configuracoes().como_dict()[FLAG] is False


def test_catalogo_texto_exato_sem_dependencias() -> None:
    assert CATALOGO[FLAG] == ("Trajeto no mapa", DESCRICAO, ())
    dependentes = [chave for chave, (_, _, exige) in CATALOGO.items() if FLAG in exige]
    assert dependentes == ["chegada_prevista"]


def test_tela_sem_chave_explica_e_nao_oferece_ligar(client, auth, adm):  # type: ignore[no-untyped-def]
    j = client.get(URL, headers=auth(adm.id)).get_json()
    item = next(i for i in j["itens"] if i["chave"] == FLAG)
    assert item["motivo_indisponibilidade"] == MSG_MAPA_SEM_CHAVE
    assert item["acoes_permitidas"] == [] and item["habilitado"] is False


def test_tela_de_configuracoes_lista_o_item_sem_campo_novo(client, auth, adm, com_chave):  # type: ignore[no-untyped-def]
    j = client.get(URL, headers=auth(adm.id)).get_json()
    item = next(i for i in j["itens"] if i["chave"] == FLAG)
    assert item == {
        "chave": FLAG,
        "rotulo": "Trajeto no mapa",
        "descricao": DESCRICAO,
        "habilitado": False,
        "exige": [],
        "motivo_indisponibilidade": None,
        "acoes_permitidas": ["ligar"],
    }


def test_flag_fora_da_exportacao_de_dados() -> None:
    from app.services.admin_dados import ESQUEMA

    assert FLAG not in ESQUEMA["configuracoes"]


# ------------------------------------------------------------------ administração
@pytest.mark.parametrize("papel", ["solicitante", "autorizador", "admin", "motorista", "vigilante"])
def test_aparece_em_eu_recursos(client, auth, repo, papel):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, motorista=True)
    h = auth(repo.novo_perfil(papel).id)
    assert client.get("/api/eu", headers=h).get_json()["recursos"][FLAG] is False
    repo.config = replace(repo.config, trajeto_mapa=True)
    assert client.get("/api/eu", headers=h).get_json()["recursos"][FLAG] is True


def test_admin_liga_e_desliga_com_auditoria(client, auth, adm, repo, com_chave):  # type: ignore[no-untyped-def]
    h = auth(adm.id)
    r = client.put(URL, headers=h, json={FLAG: True})
    assert r.status_code == 200 and r.get_json()["recursos"][FLAG] is True
    assert repo.config == replace(Configuracoes(), trajeto_mapa=True)  # nenhuma outra flag muda
    r = client.put(URL, headers=h, json={FLAG: False})
    assert r.status_code == 200 and repo.config == Configuracoes()
    ev = repo.eventos_de("configuracao_alterada")
    assert [(e["detalhes"]["recurso"], e["de"], e["para"], e["ator_id"]) for e in ev] == [
        (FLAG, "false", "true", adm.id),
        (FLAG, "true", "false", adm.id),
    ]


@pytest.mark.parametrize("papel", ["solicitante", "autorizador", "motorista", "vigilante"])
def test_nao_admin_nao_liga(client, auth, repo, papel):  # type: ignore[no-untyped-def]
    p = repo.novo_perfil(papel)
    r = client.put(URL, headers=auth(p.id), json={FLAG: True})
    assert r.status_code == 403
    assert repo.config == Configuracoes() and repo.eventos == []


def test_sem_token_recusado(client, repo):  # type: ignore[no-untyped-def]
    assert client.put(URL, json={FLAG: True}).status_code == 401
    assert repo.config == Configuracoes()


@pytest.mark.parametrize("valor", ["sim", "true", 1, 0, None, [], {}])
def test_exige_booleano(client, auth, adm, repo, valor):  # type: ignore[no-untyped-def]
    r = client.put(URL, headers=auth(adm.id), json={FLAG: valor})
    assert r.status_code == 400
    assert repo.config == Configuracoes() and repo.eventos == []


# ------------------------------------------------------------------ repositório
@pytest.mark.parametrize("valor", [True, False])
def test_repositorio_le_a_coluna(valor: bool) -> None:
    r = SupabaseRepositorio.__new__(SupabaseRepositorio)
    r._c = MagicMock()
    select = r._c.table.return_value.select
    select.return_value.limit.return_value.execute.return_value.data = [
        {
            "quilometragem": False,
            "abastecimento_manutencao": False,
            "checklist": False,
            "mfa": False,
            FLAG: valor,
        }
    ]
    assert r.ler_configuracoes().trajeto_mapa is valor
    assert FLAG in select.call_args.args[0].split(",")


# ------------------------------------------------------------------ criação só com texto
# Ligada sem chave no servidor: mapa não configurado, o texto vale (D2).
@pytest.mark.parametrize(("ligada", "sem_texto"), [(False, 400), (True, 503)])
def test_criacao_com_trajeto_de_texto(client, auth, repo, ligada, sem_texto):  # type: ignore[no-untyped-def]
    repo.config = replace(repo.config, trajeto_mapa=ligada)
    sol, veiculo = repo.novo_perfil("solicitante"), repo.novo_veiculo()
    r = criar(client, auth, sol, veiculo, trajeto="")
    assert r.status_code == sem_texto  # o texto continua obrigatório
    r = criar(client, auth, sol, veiculo)
    assert r.status_code == 201
    j = r.get_json()
    assert j["trajeto"] == "AGU -> Fórum" and j["acoes_permitidas"] == ["cancelar"]
    assert FLAG not in j
