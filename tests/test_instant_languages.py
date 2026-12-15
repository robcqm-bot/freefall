"""Localised instant commands: the packaged phrasebook, exact matching and
language selection. No model, network or keys."""

import json

import pytest

from freefall import instant

PHRASEBOOK = instant.load_phrasebook()


def test_phrasebook_is_packaged_with_the_supported_languages():
    assert len(PHRASEBOOK.by_language) >= 60
    assert {"es", "fr", "de", "ar", "zh", "en"} <= set(PHRASEBOOK.by_language)
    for code, row in PHRASEBOOK.by_language.items():
        assert row, code
        for phrase, intent in row.items():
            assert phrase == instant._normalize_phrase(phrase)
            assert intent in instant._PHRASE_INTENTS


@pytest.mark.parametrize("code", sorted(PHRASEBOOK.by_language))
def test_every_scroll_phrase_maps_to_the_existing_scroll_intents(code):
    for phrase, intent in PHRASEBOOK.by_language[code].items():
        if intent not in {"scroll_up", "scroll_down"}:
            continue
        found = instant.match(phrase, language=code)
        assert found is not None and found.kind == "scroll"
        assert found.dy == (
            -instant.DEFAULT_NOTCHES * instant.NOTCH_PX
            if intent == "scroll_up"
            else instant.DEFAULT_NOTCHES * instant.NOTCH_PX
        )


def test_english_grammar_stays_first_and_unchanged():
    assert instant.match("scroll down", language="es") == instant.match("scroll down")
    assert instant.match("scroll up 5", language="es").dy == -600


def test_localized_phrases_require_the_whole_utterance():
    assert instant.match("Desplázate hacia abajo y abre el navegador", language="es") is None
    assert instant.match("Desplázate hacia abajo por favor", language="es") is None
    assert instant.match("Desplázate hacia abajo!!!", language="es") is not None
    assert instant.match("  DESPLÁZATE HACIA ABAJO.  ", language="es") is not None


def test_explicit_language_limits_the_phrasebook_and_auto_accepts_all():
    assert instant.match("Desplázate hacia abajo", language="es") is not None
    assert instant.match("Desplázate hacia abajo", language=None) is not None
    assert instant.match("Desplázate hacia abajo", language="auto") is not None
    assert instant.match("Desplázate hacia abajo", language="en") is None
    assert instant.match("Rolle para abajo", language="es") is None


def test_spanish_extras_use_the_existing_press_intents():
    tab = instant.match("siguiente pestaña", language="es")
    assert tab is not None and tab.kind == "press" and tab.keys == ("control", "tab")
    previous = instant.match("pestaña anterior", language="es")
    assert previous is not None and previous.keys == ("control", "shift", "tab")
    zoom = instant.match("amplía el zoom", language="es", platform="macos")
    assert zoom is not None and zoom.keys == ("cmd", "=")
    zoom_out = instant.match("haz zoom out", language="es", platform="windows")
    assert zoom_out is not None and zoom_out.keys == ("control", "-")


def test_conflicting_phrasebook_phrases_are_rejected(tmp_path):
    path = tmp_path / "conflict.json"
    path.write_text(
        json.dumps(
            {
                "schema": 1,
                "languages": {
                    "xx": {
                        "scroll_up": ["Do the thing"],
                        "scroll_down": ["DO THE THING!"],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="means"):
        instant.load_phrasebook(path)


def test_malformed_phrasebooks_are_rejected(tmp_path):
    unknown_intent = tmp_path / "intent.json"
    unknown_intent.write_text(
        json.dumps({"schema": 1, "languages": {"es": {"open_app": ["abre algo"]}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unknown intent"):
        instant.load_phrasebook(unknown_intent)
    bad_schema = tmp_path / "schema.json"
    bad_schema.write_text(json.dumps({"schema": 2, "languages": {"es": {"scroll_up": ["sube"]}}}), encoding="utf-8")
    with pytest.raises(ValueError, match="schema"):
        instant.load_phrasebook(bad_schema)
