import pytest
from pydantic import ValidationError

from app.store import CourierRecord, CourierStore, PackageStore, PackageType


def test_courier_defaults_and_normalization():
    c = CourierRecord(name="  Ana ", plate="abc1d23")
    assert (c.name, c.plate, c.capacity_l, c.slack, c.kind) == ("Ana", "ABC1D23", 40, 0.85, "fixo")
    with pytest.raises(ValidationError):
        CourierRecord(name="X", kind="temporario")
    with pytest.raises(ValidationError):
        CourierRecord(name="X", slack=1.5)


def test_courier_store_crud(tmp_path):
    st = CourierStore(tmp_path / "c.json")
    a = st.save(CourierRecord(name="Zé", kind="extra"))
    b = st.save(CourierRecord(name="Ana"))
    assert a.id and b.id and a.id != b.id
    assert [c.name for c in st.all()] == ["Ana", "Zé"]  # fixos primeiro

    st.save(a.model_copy(update={"capacity_l": 55}))
    assert CourierStore(tmp_path / "c.json").get_many([a.id])[0].capacity_l == 55  # persistiu

    with pytest.raises(KeyError):
        st.get_many(["nao-existe"])
    assert st.delete(a.id) and not st.delete(a.id)
    assert [c.name for c in st.all()] == ["Ana"]

    courier = b.to_courier()
    assert (courier.id, courier.name, courier.capacity_l, courier.slack) == (b.id, "Ana", 40, 0.85)


def test_package_store_seed_and_upsert(tmp_path):
    path = tmp_path / "p.json"
    st = PackageStore(path, seed={"P": 1, "M": 2, "G": 5})
    assert st.types() == {"P": 1, "M": 2, "G": 5}

    st.save(PackageType(code="gg", volume_l=10))
    st.save(PackageType(code="M", volume_l=2.5))  # altera
    assert st.types() == {"P": 1, "M": 2.5, "G": 5, "GG": 10}

    # semente não sobrescreve cadastro existente
    assert PackageStore(path, seed={"X": 1}).types()["GG"] == 10
    assert st.delete("gg") and "GG" not in st.types()


@pytest.mark.parametrize("code", ["", "P1", "P M", "ABCDEF"])
def test_package_code_validation(code):
    with pytest.raises(ValidationError):
        PackageType(code=code, volume_l=1)


@pytest.mark.parametrize(
    "raw, digits",
    [
        ("", ""),
        ("  ", ""),
        ("(21) 99999-8888", "5521999998888"),
        ("21 9999-8888", "552199998888"),  # fixo/antigo, 8 dígitos
        ("021 99999-8888", "5521999998888"),  # zero na frente
        ("+55 21 99999-8888", "5521999998888"),
        ("+351 912 345 678", "351912345678"),  # Portugal
    ],
)
def test_whatsapp_normalization(raw, digits):
    rec = CourierRecord(name="X", whatsapp=raw)
    assert rec.whatsapp == digits
    assert rec.to_courier().whatsapp == digits


@pytest.mark.parametrize("raw", ["123", "9999-8888", "1" * 16])
def test_whatsapp_invalid(raw):
    with pytest.raises(ValidationError, match="WhatsApp"):
        CourierRecord(name="X", whatsapp=raw)
