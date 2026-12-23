import pytest

from acessos.politica import Politica, email_corporativo


@pytest.mark.parametrize(
    ("nome", "esperado"),
    [
        ("Carla Mendes", "carla.mendes@nimbus.dev"),
        ("José Antônio da Conceição", "jose.conceicao@nimbus.dev"),
        ("Ana Paula d'Ávila", "ana.davila@nimbus.dev"),
        ("  Zoë   Müller ", "zoe.muller@nimbus.dev"),
    ],
)
def test_email(nome: str, esperado: str) -> None:
    assert email_corporativo(nome) == esperado


def test_email_exige_sobrenome() -> None:
    with pytest.raises(ValueError):
        email_corporativo("Carla")


def test_soma_os_tres_blocos_e_separa_sensiveis() -> None:
    comuns, sensiveis = Politica().acessos_de("plataforma", "senior")
    assert comuns == {
        "email": ["conta"],
        "github": ["plataforma"],
        "chat": ["geral", "avisos", "plataforma"],
        "nuvem": ["leitura-basica", "infra-leitura", "deploy-homolog"],
    }
    assert sensiveis == {"github": ["infraestrutura"], "nuvem": ["deploy-producao"]}


def test_sem_sensiveis() -> None:
    assert Politica().acessos_de("risco", "pleno")[1] == {}


def test_time_fora_da_politica_e_erro() -> None:
    with pytest.raises(KeyError):
        Politica().acessos_de("juridico", "pleno")


def test_varredura_inclui_sensiveis_e_todos_os_times() -> None:
    tudo = Politica().tudo_que_existe()
    assert set(tudo["github"]) == {"pagamentos", "risco", "plataforma", "infraestrutura", "dados"}
    assert set(tudo["chat"]) == {"geral", "avisos", "pagamentos", "risco", "plataforma", "dados"}
