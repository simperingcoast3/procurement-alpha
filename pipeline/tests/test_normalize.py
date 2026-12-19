from pa.matching.normalize import distinctive_core, is_common_word, is_distinctive, normalise, normalise_ch_number


def test_legal_suffixes_removed():
    assert normalise("BAE SYSTEMS PLC") == "bae systems"
    assert normalise("Serco Limited") == normalise("SERCO LTD") == "serco"
    assert normalise("The Sage Group plc.") == "sage group"
    assert normalise("Marks & Spencer Group P.L.C.") == "marks and spencer group"
    assert normalise("Acme (UK) Ltd") == "acme uk"
    assert normalise("Foo Holdings Public Limited Company") == "foo holdings"


def test_core_and_distinctiveness():
    assert distinctive_core("babcock international group") == "babcock"
    assert distinctive_core("bae systems") == "bae systems"        # industry words are kept
    assert distinctive_core("primary health properties") == "primary health properties"
    assert not is_distinctive("global solutions")
    assert not is_distinctive("abc")
    assert is_distinctive("qinetiq")


def test_ch_numbers():
    assert normalise_ch_number("2061898") == "02061898"
    assert normalise_ch_number("SC 123") == "SC000123"
    assert normalise_ch_number("OC123456") == "OC123456"
    assert normalise_ch_number("") is None
    assert normalise_ch_number("123456789") is None


def test_lot_annotations_and_common_words():
    assert normalise("Kier Construction Limited (1, 2, 3, 4)") == "kier construction"
    assert is_common_word("future") and is_common_word("berkeley")
    assert not is_common_word("qinetiq") and not is_common_word("morgan sindall")
