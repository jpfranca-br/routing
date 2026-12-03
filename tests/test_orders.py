import pytest

from app.orders import parse_order_line, parse_order_types, parse_package_spec

TYPES = parse_order_types("P=1, M=2, G=5")


def test_parse_order_types():
    assert TYPES == {"P": 1.0, "M": 2.0, "G": 5.0}
    assert parse_order_types("P=2.5") == {"P": 2.5}  # "," separa tipos; decimal usa ponto


@pytest.mark.parametrize(
    "spec, liters",
    [("P", 1), ("m", 2), ("2M+P", 5), ("2M P", 5), ("P,G", 6), ("3g", 15), ("2 M", 4)],
)
def test_parse_package_spec(spec, liters):
    assert parse_package_spec(spec, TYPES) == liters


@pytest.mark.parametrize("spec", ["", "X", "2", "M-P"])
def test_parse_package_spec_invalid(spec):
    with pytest.raises(ValueError):
        parse_package_spec(spec, TYPES)


def test_parse_order_line():
    ln = parse_order_line("1234 ; Rua X, 10 - Botafogo ; 2m+p", TYPES)
    assert (ln.order_id, ln.address, ln.package, ln.volume_l, ln.error) == (
        "1234", "Rua X, 10 - Botafogo", "2M+P", 5, None)

    tab = parse_order_line("A-77\tAv. Atlântica, 1702\tG", TYPES)  # colado de planilha
    assert (tab.order_id, tab.address, tab.volume_l) == ("A-77", "Av. Atlântica, 1702", 5)

    no_id = parse_order_line(" ; Rua Z, 1 ; P", TYPES)  # nº do pedido é opcional (informativo)
    assert no_id.order_id == "" and no_id.error is None


@pytest.mark.parametrize(
    "line, msg",
    [
        ("Rua Y, 5 ; M", "3 campos"),
        ("1 ; Rua Y, 5", "3 campos"),
        ("1 ; Rua Y ; 5 ; M", "3 campos"),
        ("1 ;  ; M", "endereço vazio"),
        ("1 ; Rua Y, 5 ; XG", "não cadastrada"),
    ],
)
def test_parse_order_line_errors(line, msg):
    assert msg in parse_order_line(line, TYPES).error
