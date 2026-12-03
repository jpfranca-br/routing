import pytest

from app.orders import parse_couriers, parse_order_line, parse_order_spec, parse_order_types

TYPES = parse_order_types("P=1, M=2, G=5")


def test_parse_order_types():
    assert TYPES == {"P": 1.0, "M": 2.0, "G": 5.0}
    assert parse_order_types("P=2.5") == {"P": 2.5}  # "," separa tipos; decimal usa ponto


@pytest.mark.parametrize(
    "spec, liters",
    [("P", 1), ("m", 2), ("2M+P", 5), ("2M P", 5), ("P,G", 6), ("3g", 15), ("2 M", 4)],
)
def test_parse_order_spec(spec, liters):
    assert parse_order_spec(spec, TYPES) == liters


@pytest.mark.parametrize("spec", ["", "X", "2", "M-P"])
def test_parse_order_spec_invalid(spec):
    with pytest.raises(ValueError):
        parse_order_spec(spec, TYPES)


def test_parse_order_line():
    ln = parse_order_line("Rua X, 10 - Botafogo ; 2m+p", TYPES)
    assert (ln.address, ln.order, ln.volume_l, ln.error) == ("Rua X, 10 - Botafogo", "2M+P", 5, None)

    tab = parse_order_line("Av. Atlântica, 1702\tG", TYPES)  # colado de planilha
    assert tab.address == "Av. Atlântica, 1702" and tab.volume_l == 5

    assert "sem tipo" in parse_order_line("Rua Y, 5", TYPES).error
    assert "desconhecido" in parse_order_line("Rua Y, 5 ; XG", TYPES).error


def test_parse_couriers():
    cs = parse_couriers("40, 40, 60")
    assert [c.capacity_l for c in cs] == [40, 40, 60]
    assert [c.name for c in cs] == ["Entregador 1", "Entregador 2", "Entregador 3"]

    named = parse_couriers("João 40; Ana 62.5L")
    assert [(c.name, c.capacity_l) for c in named] == [("João", 40), ("Ana", 62.5)]

    assert len(parse_couriers("40\n50\n")) == 2
    with pytest.raises(ValueError):
        parse_couriers("João")
    with pytest.raises(ValueError):
        parse_couriers(" , ")
