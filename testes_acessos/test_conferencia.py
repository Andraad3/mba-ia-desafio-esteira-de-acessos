import pytest

from acessos.conferencia import TextoDoRH

CARGOS = ["Engenheiro de software", "Engenheiro de dados", "Analista de produto"]
NIVEIS = ["junior", "pleno", "senior"]


def rh(*mensagens: str) -> TextoDoRH:
    return TextoDoRH(list(mensagens), CARGOS, NIVEIS)


@pytest.mark.parametrize(
    ("texto", "cargo"),
    [
        ("Carla, engenheira de software plena", "Engenheiro de software"),
        ("Carla, engenheira sênior de software", "Engenheiro de software"),
        ("eng. de software sr.", "Engenheiro de software"),
        ("analista de produtos", "Analista de produto"),
        ("ENGENHEIRO DE DADOS", "Engenheiro de dados"),
    ],
)
def test_cargo_citado(texto: str, cargo: str) -> None:
    assert rh(texto).cita_cargo(cargo)


def test_cargo_nao_citado() -> None:
    assert not rh("advogada plena no time de Dados").cita_cargo("Engenheiro de dados")


@pytest.mark.parametrize(
    ("texto", "nivel"),
    [
        ("plena", "pleno"),
        ("pl.", "pleno"),
        ("sênior", "senior"),
        ("Sr.", "senior"),
        ("jr", "junior"),
        ("Júnior", "junior"),
    ],
)
def test_nivel_citado(texto: str, nivel: str) -> None:
    assert rh(f"engenheira de software {texto}").cita_nivel(nivel)


def test_nivel_nao_citado() -> None:
    assert not rh("engenheira de software especialista").cita_nivel("senior")


def test_cargo_nao_vale_como_time() -> None:
    assert not rh("Admissão do Joel Lima, engenheiro de dados pleno").cita_time("Dados")
    assert not rh("Admissão do Joel Lima, engenheiro pleno de dados").cita_time("Dados")


@pytest.mark.parametrize(
    "mensagens",
    [
        ["engenheiro de dados pleno no time de Dados"],
        ["engenheiro de dados pleno", "Dados"],
        ["analista de produto", "É do time Jurídico", "É do time de dados"],
        ["time dados, engenheiro de dados"],
    ],
)
def test_time_citado(mensagens: list[str]) -> None:
    assert rh(*mensagens).cita_time("Dados")


def test_time_trocado_pelo_modelo() -> None:
    assert not rh("É do time Jurídico").cita_time("Risco")


def test_pessoa_inventada() -> None:
    assert rh("Admissão da Carla Mendes").cita_pessoa("Carla Mendes")
    assert not rh("Admissão da Carla").cita_pessoa("Carla Souza")
