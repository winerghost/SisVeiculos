"""Rotas do trajeto no mapa. Só traduzem HTTP <-> service.

POST com corpo JSON nas três consultas: texto e coordenadas nunca vão na URL (logs de acesso).
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, g, jsonify, request
from limits import parse
from werkzeug.exceptions import TooManyRequests

from app.auth.decoradores import requer_auth
from app.extensions import chave_usuario, deps, ip_cliente, limiter
from app.mapa.central import CentralMapa
from app.services.mapa import ServicoMapa

mapa = Blueprint("mapa", __name__, url_prefix="/api/mapa")

PAPEIS = ("solicitante", "autorizador", "admin", "vigilante")  # os mesmos de POST /requisicoes


@mapa.before_request
def _por_ip() -> None:
    """Limite padrão por IP antes da autenticação, para limitar também 401/403 repetidos.

    O Flask-Limiter não aplica o padrão a rotas com limite próprio, e o próprio só roda depois do
    login. O GET de config não tem limite próprio: já recebe o padrão (não contar duas vezes).
    """
    if request.method != "POST":
        return
    limite = parse(deps().config.limite_padrao)
    if not limiter.limiter.hit(limite, "mapa_ip", request.endpoint or "", ip_cliente()):
        raise TooManyRequests()


def _limite() -> str:
    cfg = deps().config
    return f"{cfg.mapa_limite_usuario_minuto} per minute; {cfg.mapa_limite_usuario_dia} per day"


# Um só contador por usuário para as três operações.
_por_usuario = limiter.shared_limit(_limite, scope="mapa", key_func=chave_usuario)


def _servico() -> ServicoMapa:
    d = deps()
    return ServicoMapa(d.repo, d.mapa or CentralMapa(None), d.config)


@mapa.get("/config")
@requer_auth(*PAPEIS)
def obter_config() -> Any:
    return jsonify(_servico().configuracao(g.perfil))


@mapa.post("/buscar")
@requer_auth(*PAPEIS)
@_por_usuario
def buscar() -> Any:
    return jsonify(_servico().buscar(g.perfil, request.get_json(silent=True)))


@mapa.post("/reverter")
@requer_auth(*PAPEIS)
@_por_usuario
def reverter() -> Any:
    return jsonify(_servico().reverter(g.perfil, request.get_json(silent=True)))


@mapa.post("/rota")
@requer_auth(*PAPEIS)
@_por_usuario
def rota() -> Any:
    return jsonify(_servico().rota(g.perfil, request.get_json(silent=True)))
