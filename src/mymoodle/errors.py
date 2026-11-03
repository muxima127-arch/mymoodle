"""Erros do Moodle traduzidos para mensagens que se percebem."""

from __future__ import annotations


class MoodleError(Exception):
    """Erro com mensagem pronta a mostrar ao utilizador."""


# errorcode do Moodle -> explicação
_HINTS = {
    "invalidtoken": "Token inválido ou expirado. Corre `mymoodle auth login` outra vez.",
    "accessexception": (
        "Sem permissão para esta função. É normal em contas de aluno: "
        "a faculdade pode não a ter aberto."
    ),
    "invalidparameter": "O Moodle recusou os parâmetros (ID de curso errado ou função diferente nesta versão).",
    "invalidrecord": "O Moodle não encontrou esse registo (ID inexistente).",
    "webservicesnotenabled": "O web service está desativado neste Moodle. Não há API oficial para ti.",
    "servicenotavailable": "O serviço Moodle Mobile não está disponível para alunos neste Moodle.",
    "enablewsdescription": "O web service está desativado neste Moodle. Não há API oficial para ti.",
    "invalidlogin": "Utilizador ou password errados (ou a conta usa SSO e não tem password local).",
    "requireloginerror": "Sessão exigida: o Moodle não aceitou o token.",
    "nopermissions": "Sem permissão para esta ação.",
}


def explain(errorcode: str, message: str = "") -> MoodleError:
    hint = _HINTS.get(errorcode)
    if hint:
        return MoodleError(f"{hint} [{errorcode}]")
    return MoodleError(f"Erro do Moodle [{errorcode}]: {message}".strip())


class NetworkOrSSOError(MoodleError):
    """A resposta não é JSON do Moodle: rede em baixo, SSO, CAPTCHA ou página de manutenção."""
